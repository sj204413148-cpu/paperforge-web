"""Pure-Python LaTeX -> native OOXML Math (OMML m:oMath) converter for Word / WPS.

Supports fractions, roots, superscripts/subscripts, n-ary operators (sum/prod/int),
accents (hat/bar/tilde/vec/dot/overline), matrices, delimited groups, Greek letters,
mathematical symbols, and text/font commands. Built strictly on lxml.etree (ships with
python-docx) with zero external binaries or Node dependencies.
"""
from __future__ import annotations

import re
from typing import Any

from lxml import etree

M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _m(tag: str, *, nsmap: dict[str, str] | None = None, **attrs: str) -> etree._Element:
    el = etree.Element(f"{{{M_NS}}}{tag}", nsmap=nsmap)
    for k, v in attrs.items():
        el.set(f"{{{M_NS}}}{k}", v)
    return el


def _w(tag: str, **attrs: str) -> etree._Element:
    el = etree.Element(f"{{{W_NS}}}{tag}")
    for k, v in attrs.items():
        el.set(f"{{{W_NS}}}{k}", v)
    return el


def _m_run(text: str, *, italic: bool | None = None, bold: bool = False, normal_text: bool = False) -> etree._Element:
    r = _m("r")
    if normal_text or bold or italic is False:
        rpr = _m("rPr")
        if normal_text:
            rpr.append(_m("nor"))
        if bold and italic is False:
            sty = _m("sty", val="b")
            rpr.append(sty)
        elif bold:
            rpr.append(_m("sty", val="bi"))
        elif italic is False:
            rpr.append(_m("sty", val="p"))
        r.append(rpr)
    wrpr = _w("rPr")
    wrpr.append(_w("rFonts", ascii="Cambria Math", hAnsi="Cambria Math"))
    r.append(wrpr)
    t = _m("t")
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    t.text = text
    r.append(t)
    return r


def _m_group(tag: str, nodes: list[etree._Element]) -> etree._Element:
    el = _m(tag)
    for n in nodes:
        el.append(n)
    return el


_SYMBOLS: dict[str, str] = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ",
    "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ", "eta": "η",
    "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ",
    "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ",
    "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ",
    "upsilon": "υ", "phi": "φ", "varphi": "φ", "chi": "χ",
    "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ",
    "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ",
    "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥",
    "neq": "≠", "ne": "≠", "approx": "≈", "equiv": "≡",
    "sim": "∼", "simeq": "≃", "propto": "∝",
    "times": "×", "div": "÷", "pm": "±", "mp": "∓",
    "cdot": "·", "cdots": "⋯", "ldots": "…", "dots": "…",
    "infty": "∞", "partial": "∂", "nabla": "∇",
    "in": "∈", "notin": "∉", "subset": "⊂", "subseteq": "⊆",
    "supset": "⊃", "supseteq": "⊇", "cup": "∪", "cap": "∩",
    "emptyset": "∅", "forall": "∀", "exists": "∃",
    "rightarrow": "→", "to": "→", "leftarrow": "←",
    "Rightarrow": "⇒", "Leftarrow": "⇐", "Leftrightarrow": "⇔",
    "leftrightarrow": "↔", "mapsto": "↦",
    "perp": "⊥", "parallel": "∥", "angle": "∠", "degree": "°",
    "mid": "∣", "nmid": "∤", "Vert": "‖", "|": "‖",
    "langle": "⟨", "rangle": "⟩",
    "lfloor": "⌊", "rfloor": "⌋", "lceil": "⌈", "rceil": "⌉",
    "triangleq": "≜", "coloneqq": "≔", "iff": "⇔", "implies": "⇒",
    "neg": "¬", "land": "∧", "lor": "∨",
    "oplus": "⊕", "otimes": "⊗", "odot": "⊙",
    "circ": "∘", "star": "⋆", "dagger": "†",
    "ell": "ℓ", "hbar": "ℏ", "Re": "ℜ", "Im": "ℑ",
    "top": "⊤", "bot": "⊥", "prime": "′",
    "vdots": "⋮", "ddots": "⋱",
    "arg": "arg", "max": "max", "min": "min", "log": "log",
    "ln": "ln", "exp": "exp", "sin": "sin", "cos": "cos",
    "tan": "tan", "lim": "lim", "sup": "sup", "inf": "inf",
    "quad": " ", "qquad": "  ", ",": " ", ";": " ", " ": " ",
    "{": "{", "}": "}", "%": "%", "_": "_",
}

_MATHBB_MAP: dict[str, str] = {
    "A": "𝔸", "B": "𝔹", "C": "ℂ", "D": "𝔻", "E": "𝔼", "F": "𝔽", "G": "𝔾",
    "H": "ℍ", "I": "𝕀", "J": "𝕁", "K": "𝕂", "L": "𝕃", "M": "𝕄", "N": "ℕ",
    "O": "𝕆", "P": "ℙ", "Q": "ℚ", "R": "ℝ", "S": "𝕊", "T": "𝕋", "U": "𝕌",
    "V": "𝕍", "W": "𝕎", "X": "𝕏", "Y": "𝕐", "Z": "ℤ",
    "0": "𝟘", "1": "𝟙", "2": "𝟚", "3": "𝟛", "4": "𝟜",
    "5": "𝟝", "6": "𝟞", "7": "𝟟", "8": "𝟠", "9": "𝟡",
}

_MATHCAL_MAP: dict[str, str] = {
    "A": "𝒜", "B": "ℬ", "C": "𝒞", "D": "𝒟", "E": "ℰ", "F": "ℱ", "G": "𝒢",
    "H": "ℋ", "I": "ℐ", "J": "𝒥", "K": "𝒦", "L": "ℒ", "M": "ℳ", "N": "𝒩",
    "O": "𝒪", "P": "𝒫", "Q": "𝒬", "R": "ℛ", "S": "𝒮", "T": "𝒯", "U": "𝒰",
    "V": "𝒱", "W": "𝒲", "X": "𝒳", "Y": "𝒴", "Z": "𝒵",
}

_MATHFRAK_MAP: dict[str, str] = {
    "A": "𝔄", "B": "𝔅", "C": "ℭ", "D": "𝔇", "E": "𝔈", "F": "𝔉", "G": "𝔊",
    "H": "ℌ", "I": "ℑ", "J": "𝔍", "K": "𝔎", "L": "𝔏", "M": "𝔐", "N": "𝔑",
    "O": "𝔒", "P": "𝔓", "Q": "𝔔", "R": "ℜ", "S": "𝔖", "T": "𝔗", "U": "𝔘",
    "V": "𝔙", "W": "𝔚", "X": "𝔛", "Y": "𝔜", "Z": "ℨ",
    "a": "𝔞", "b": "𝔟", "c": "𝔠", "d": "𝔡", "e": "𝔢", "f": "𝔣", "g": "𝔤",
    "h": "𝔥", "i": "𝔦", "j": "𝔧", "k": "𝔨", "l": "𝔩", "m": "𝔪", "n": "𝔫",
    "o": "𝔬", "p": "𝔭", "q": "𝔮", "r": "𝔯", "s": "𝔰", "t": "𝔱", "u": "𝔲",
    "v": "𝔳", "w": "𝔴", "x": "𝔵", "y": "𝔶", "z": "𝔷",
}

_MATH_ALPHABET_TABLES: dict[str, dict[str, str]] = {
    "mathbb": _MATHBB_MAP,
    "mathcal": _MATHCAL_MAP,
    "mathscr": _MATHCAL_MAP,
    "mathfrak": _MATHFRAK_MAP,
}


def _map_math_alphabet(raw: str, table: dict[str, str]) -> str:
    return "".join(table.get(ch, ch) for ch in raw)

_NARY_OPS: dict[str, str] = {
    "sum": "∑",
    "prod": "∏",
    "int": "∫",
    "iint": "∬",
    "oint": "∮",
    "bigcup": "⋃",
    "bigcap": "⋂",
}

_ACCENTS: dict[str, str] = {
    "hat": "\u0302",
    "widehat": "\u0302",
    "tilde": "\u0303",
    "widetilde": "\u0303",
    "vec": "\u20d7",
    "dot": "\u0307",
    "ddot": "\u0308",
}

_MATRIX_DELIMS: dict[str, tuple[str, str]] = {
    "pmatrix": ("(", ")"),
    "bmatrix": ("[", "]"),
    "vmatrix": ("|", "|"),
    "Vmatrix": ("‖", "‖"),
    "Bmatrix": ("{", "}"),
    "matrix": ("", ""),
    "cases": ("{", ""),
    "aligned": ("", ""),
    "align": ("", ""),
    "align*": ("", ""),
    "gathered": ("", ""),
    "array": ("", ""),
}

_TEXT_CMDS = {"text", "textrm", "mathrm", "operatorname", "mbox"}
_BOLD_CMDS = {"mathbf", "boldsymbol", "bm"}
_PLAIN_FUNC_CMDS = {
    "arg", "argmin", "argmax", "max", "min", "log", "ln", "exp",
    "sin", "cos", "tan", "lim", "sup", "inf", "softmax", "diag", "tr", "Var", "Cov", "Pr",
}


class _LatexParser:
    def __init__(self, src: str) -> None:
        self.src = (src or "").strip()
        self.pos = 0
        self.n = len(self.src)

    def _skip_ws(self) -> None:
        while self.pos < self.n and self.src[self.pos].isspace():
            self.pos += 1

    def _peek(self) -> str:
        return self.src[self.pos] if self.pos < self.n else ""

    def _read_cmd(self) -> str:
        # Assumes current char is '\'
        self.pos += 1
        if self.pos >= self.n:
            return ""
        ch = self.src[self.pos]
        if ch.isalpha():
            start = self.pos
            while self.pos < self.n and self.src[self.pos].isalpha():
                self.pos += 1
            return self.src[start : self.pos]
        self.pos += 1
        return ch

    def _read_group_raw(self) -> str:
        self._skip_ws()
        if self._peek() != "{":
            return ""
        depth = 0
        start = self.pos + 1
        while self.pos < self.n:
            c = self.src[self.pos]
            if c == "\\":
                self.pos += 2
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    content = self.src[start : self.pos]
                    self.pos += 1
                    return content
            self.pos += 1
        return self.src[start:]

    def _read_bracket_raw(self) -> str | None:
        self._skip_ws()
        if self._peek() != "[":
            return None
        depth = 0
        start = self.pos + 1
        while self.pos < self.n:
            c = self.src[self.pos]
            if c == "[":
                depth += 1
            elif c == "]":
                depth -= 1
                if depth == 0:
                    content = self.src[start : self.pos]
                    self.pos += 1
                    return content
            self.pos += 1
        return None

    def _parse_arg(self) -> list[etree._Element]:
        self._skip_ws()
        if self._peek() == "{":
            return self._parse_sub(self._read_group_raw())
        node = self._parse_atom()
        return [node] if node is not None else []

    def _parse_sub(self, sub_src: str) -> list[etree._Element]:
        return _LatexParser(sub_src).parse_nodes()

    def parse_nodes(self, stop_tokens: tuple[str, ...] = ()) -> list[etree._Element]:
        nodes: list[etree._Element] = []
        while self.pos < self.n:
            self._skip_ws()
            if self.pos >= self.n:
                break
            if any(self.src.startswith(tok, self.pos) for tok in stop_tokens):
                break
            ch = self._peek()
            if ch == "}":
                self.pos += 1
                break
            if ch == "&":
                break
            if self.src.startswith(r"\\", self.pos):
                break
            if self.src.startswith(r"\right", self.pos):
                break
            if self.src.startswith(r"\end{", self.pos):
                break

            atom = self._parse_atom()
            if atom is None:
                continue

            # Check for trailing _sub and/or ^sup scripts (unless atom already handled n-ary)
            if atom.tag == f"{{{M_NS}}}nary":
                nodes.append(atom)
                continue

            sub_nodes: list[etree._Element] | None = None
            sup_nodes: list[etree._Element] | None = None
            while True:
                self._skip_ws()
                p = self._peek()
                if p == "_":
                    self.pos += 1
                    sub_nodes = self._parse_arg()
                elif p == "^":
                    self.pos += 1
                    sup_nodes = self._parse_arg()
                else:
                    break

            if sub_nodes is not None and sup_nodes is not None:
                el = _m("sSubSup")
                el.append(_m_group("e", [atom]))
                el.append(_m_group("sub", sub_nodes))
                el.append(_m_group("sup", sup_nodes))
                nodes.append(el)
            elif sub_nodes is not None:
                el = _m("sSub")
                el.append(_m_group("e", [atom]))
                el.append(_m_group("sub", sub_nodes))
                nodes.append(el)
            elif sup_nodes is not None:
                el = _m("sSup")
                el.append(_m_group("e", [atom]))
                el.append(_m_group("sup", sup_nodes))
                nodes.append(el)
            else:
                nodes.append(atom)
        return nodes

    def _parse_atom(self) -> etree._Element | None:
        self._skip_ws()
        if self.pos >= self.n:
            return None
        ch = self._peek()
        if ch == "{":
            inner = self._parse_sub(self._read_group_raw())
            if len(inner) == 1:
                return inner[0]
            return _m_run("") if not inner else self._wrap_group(inner)
        if ch == "\\":
            return self._parse_command()
        if ch in ("_", "^"):
            # Orphan script without explicit base -> attach to empty base
            return _m_run("")
        self.pos += 1
        return _m_run(ch)

    def _wrap_group(self, inner: list[etree._Element]) -> etree._Element:
        # Use borderless delimiter or boxless grouping via m:d with empty chars when needed
        d = _m("d")
        dpr = _m("dPr")
        dpr.append(_m("begChr", val=""))
        dpr.append(_m("endChr", val=""))
        d.append(dpr)
        d.append(_m_group("e", inner))
        return d

    def _parse_command(self) -> etree._Element | None:
        cmd = self._read_cmd()
        if not cmd:
            return None

        if cmd in ("frac", "dfrac", "tfrac"):
            num = self._parse_arg()
            den = self._parse_arg()
            f = _m("f")
            f.append(_m_group("num", num))
            f.append(_m_group("den", den))
            return f

        if cmd == "sqrt":
            deg_raw = self._read_bracket_raw()
            body = self._parse_arg()
            rad = _m("rad")
            rpr = _m("radPr")
            if deg_raw is None:
                rpr.append(_m("degHide", val="1"))
            rad.append(rpr)
            rad.append(_m_group("deg", self._parse_sub(deg_raw) if deg_raw is not None else []))
            rad.append(_m_group("e", body))
            return rad

        if cmd in _NARY_OPS:
            op_char = _NARY_OPS[cmd]
            sub_nodes: list[etree._Element] = []
            sup_nodes: list[etree._Element] = []
            while True:
                self._skip_ws()
                if self._peek() == "_":
                    self.pos += 1
                    sub_nodes = self._parse_arg()
                elif self._peek() == "^":
                    self.pos += 1
                    sup_nodes = self._parse_arg()
                else:
                    break
            body = self._parse_arg()
            nary = _m("nary")
            npr = _m("naryPr")
            npr.append(_m("chr", val=op_char))
            if not sub_nodes:
                npr.append(_m("subHide", val="1"))
            if not sup_nodes:
                npr.append(_m("supHide", val="1"))
            nary.append(npr)
            nary.append(_m_group("sub", sub_nodes))
            nary.append(_m_group("sup", sup_nodes))
            nary.append(_m_group("e", body))
            return nary

        if cmd in _ACCENTS:
            body = self._parse_arg()
            acc = _m("acc")
            apr = _m("accPr")
            apr.append(_m("chr", val=_ACCENTS[cmd]))
            acc.append(apr)
            acc.append(_m_group("e", body))
            return acc

        if cmd in ("bar", "overline"):
            body = self._parse_arg()
            bar = _m("bar")
            bpr = _m("barPr")
            bpr.append(_m("pos", val="top"))
            bar.append(bpr)
            bar.append(_m_group("e", body))
            return bar

        if cmd == "underline":
            body = self._parse_arg()
            bar = _m("bar")
            bpr = _m("barPr")
            bpr.append(_m("pos", val="bot"))
            bar.append(bpr)
            bar.append(_m_group("e", body))
            return bar

        if cmd in _MATH_ALPHABET_TABLES:
            self._skip_ws()
            if self._peek() == "{":
                raw = self._read_group_raw()
            elif self.pos < self.n:
                raw = self.src[self.pos]
                self.pos += 1
            else:
                raw = ""
            return _m_run(_map_math_alphabet(raw, _MATH_ALPHABET_TABLES[cmd]), italic=False)

        if cmd in _TEXT_CMDS:
            raw = self._read_group_raw()
            return _m_run(raw, normal_text=True, italic=False)

        if cmd in _BOLD_CMDS:
            raw = self._read_group_raw()
            return _m_run(raw, bold=True, italic=False)

        if cmd == "left":
            self._skip_ws()
            beg = self._read_delim_char()
            inner = self.parse_nodes()
            end = ")"
            if self.src.startswith(r"\right", self.pos):
                self.pos += len(r"\right")
                self._skip_ws()
                end = self._read_delim_char()
            d = _m("d")
            dpr = _m("dPr")
            dpr.append(_m("begChr", val="" if beg == "." else beg))
            dpr.append(_m("endChr", val="" if end == "." else end))
            d.append(dpr)
            d.append(_m_group("e", inner))
            return d

        if cmd == "begin":
            env = self._read_group_raw().strip()
            return self._parse_environment(env)

        if cmd in _PLAIN_FUNC_CMDS:
            return _m_run(cmd, italic=False)

        if cmd in _SYMBOLS:
            return _m_run(_SYMBOLS[cmd], italic=False if not _SYMBOLS[cmd].isalpha() else None)

        # Fallback: preserve unknown command cleanly as plain text
        return _m_run("\\" + cmd, italic=False)

    def _read_delim_char(self) -> str:
        if self.pos >= self.n:
            return ""
        c = self.src[self.pos]
        if c == "\\":
            nxt = self._read_cmd()
            return _SYMBOLS.get(nxt, nxt)
        self.pos += 1
        return c

    def _parse_environment(self, env: str) -> etree._Element:
        end_marker = f"\\end{{{env}}}"
        end_idx = self.src.find(end_marker, self.pos)
        if end_idx == -1:
            body_raw = self.src[self.pos :]
            self.pos = self.n
        else:
            body_raw = self.src[self.pos : end_idx]
            self.pos = end_idx + len(end_marker)

        if env in _MATRIX_DELIMS:
            cleaned_body = body_raw
            if env == "array":
                # Strip leading column alignment spec such as {lcr}
                cleaned_body = re.sub(r"^\s*\{[^}]*\}", "", cleaned_body, count=1)
            rows_raw = [r.strip() for r in re.split(r"\\\\", cleaned_body) if r.strip()]
            col_count = max((len(r.split("&")) for r in rows_raw), default=1)
            m_el = _m("m")
            if env in ("cases", "aligned", "align", "align*"):
                mpr = _m("mPr")
                mcs = _m("mcs")
                for _ci in range(col_count):
                    mc = _m("mc")
                    mcpr = _m("mcPr")
                    mcpr.append(_m("count", val="1"))
                    mcpr.append(_m("mcJc", val="left"))
                    mc.append(mcpr)
                    mcs.append(mc)
                mpr.append(mcs)
                m_el.append(mpr)
            for row_s in rows_raw:
                mr = _m("mr")
                cells = [c.strip() for c in row_s.split("&")]
                while len(cells) < col_count:
                    cells.append("")
                for cell_s in cells:
                    mr.append(_m_group("e", _LatexParser(cell_s).parse_nodes()))
                m_el.append(mr)
            beg, end = _MATRIX_DELIMS[env]
            if beg or end:
                d = _m("d")
                dpr = _m("dPr")
                dpr.append(_m("begChr", val=beg))
                dpr.append(_m("endChr", val=end))
                d.append(dpr)
                d.append(_m_group("e", [m_el]))
                return d
            return m_el

        return _m_run(body_raw.strip(), normal_text=True, italic=False)


def latex_to_omml(latex: str) -> etree._Element:
    """Convert a LaTeX math expression into an OOXML `<m:oMath>` element."""
    cleaned = (latex or "").strip()
    if not cleaned:
        raise ValueError("empty latex formula")
    omath = _m("oMath", nsmap={"m": M_NS, "w": W_NS})
    nodes = _LatexParser(cleaned).parse_nodes()
    if not nodes:
        raise ValueError("no math nodes parsed")
    for node in nodes:
        omath.append(node)
    return omath


def append_omml_to_paragraph(paragraph: Any, latex: str) -> bool:
    """Append a native editable OMML equation to a python-docx paragraph.

    Returns True on success, False if conversion failed (caller should fall back to text runs).
    """
    try:
        omath = latex_to_omml(latex)
        paragraph._p.append(omath)
        return True
    except Exception:
        return False
