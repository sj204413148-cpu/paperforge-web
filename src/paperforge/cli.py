"""Command-line entry point: `paperforge serve | create-admin | grant-credits`."""
from __future__ import annotations

import argparse
import atexit
import os
import sys
import threading
import time
import urllib.request
import webbrowser


def _open_when_ready(host: str, port: int, timeout_steps: int = 60) -> None:
    target_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    health_url = f"http://{target_host}:{port}/api/v1/health"
    page_url = f"http://{target_host}:{port}"
    for _ in range(timeout_steps):
        try:
            with urllib.request.urlopen(health_url, timeout=1.0) as resp:
                if resp.status == 200:
                    webbrowser.open(page_url)
                    return
        except Exception:
            time.sleep(0.25)


def main() -> None:
    parser = argparse.ArgumentParser(prog="paperforge", description="文枢 · 多智能体学术写作工作台")
    sub = parser.add_subparsers(dest="cmd")

    serve = sub.add_parser("serve", help="启动 Web 服务")
    serve.add_argument("--host", default=os.getenv("PAPERFORGE_HOST", "127.0.0.1"))
    serve.add_argument("--port", type=int, default=int(os.getenv("PAPERFORGE_PORT", "8848")))
    serve.add_argument("--reload", action="store_true")
    serve.add_argument("--open", action="store_true", help="服务就绪后自动在浏览器打开")

    admin_cmd = sub.add_parser("create-admin", help="创建或提升管理员账号")
    admin_cmd.add_argument("--email", required=True)
    admin_cmd.add_argument("--password", required=True)
    admin_cmd.add_argument("--username", default="管理员")

    grant_cmd = sub.add_parser("grant-credits", help="为用户发放或扣减平台积分额度")
    grant_cmd.add_argument("--email", required=True)
    grant_cmd.add_argument("--amount", type=int, required=True)
    grant_cmd.add_argument("--reason", default="管理员 CLI 调整额度")

    cleanup_cmd = sub.add_parser("cleanup", help="清理过期令牌、验证码、历史任务事件与旧导出文件")
    cleanup_cmd.add_argument("--days", type=int, default=30, help="数据库过期记录保留天数")
    cleanup_cmd.add_argument("--export-days", type=int, default=7, help="导出临时文件保留天数")

    args = parser.parse_args()

    if args.cmd in (None, "serve"):
        import uvicorn

        from .config import get_data_dir

        host = getattr(args, "host", "127.0.0.1")
        port = getattr(args, "port", 8848)
        pid_file = get_data_dir() / ".server.pid"
        try:
            pid_file.parent.mkdir(parents=True, exist_ok=True)
            pid_file.write_text(str(os.getpid()), encoding="utf-8")

            def _clear_pid() -> None:
                try:
                    if pid_file.exists() and pid_file.read_text(encoding="utf-8").strip() == str(os.getpid()):
                        pid_file.unlink(missing_ok=True)
                except OSError:
                    pass

            atexit.register(_clear_pid)
        except OSError:
            pass
        if getattr(args, "open", False):
            threading.Thread(target=_open_when_ready, args=(host, port), daemon=True).start()

        uvicorn.run(
            "paperforge.api:app",
            host=host,
            port=port,
            reload=getattr(args, "reload", False),
        )
        return

    from . import billing, crypto, storage

    storage.init_db()
    if args.cmd == "create-admin":
        email = args.email.strip().lower()
        existing = storage.get_user_by_email(email)
        if existing:
            storage.promote_user_admin(str(existing["id"]))
            print(f"已将现有用户提升为管理员：{email}")
        else:
            pw_hash = crypto.hash_password(args.password)
            init_credits = billing.effective_initial_user_credits()
            u = storage.create_user(email, args.username, pw_hash, role="admin", initial_credits=init_credits)
            print(f"已创建管理员账号：{u['email']}（初始额度 {u['credit_balance']}）")
        return

    if args.cmd == "grant-credits":
        email = args.email.strip().lower()
        u = storage.get_user_by_email(email)
        if not u:
            print(f"未找到用户：{email}", file=sys.stderr)
            sys.exit(1)
        new_bal = storage.adjust_user_credits(str(u["id"]), args.amount, args.reason)
        print(f"已调整 {email} 额度 {args.amount:+d}，当前余额：{new_bal}")
        return

    if args.cmd == "cleanup":
        from .blob import blob_store

        db_res = storage.cleanup_expired_records(retention_days=args.days)
        exp_removed = blob_store.cleanup_old_exports(max_age_days=args.export_days)
        print(
            f"清理完成：refresh_tokens={db_res['refresh_tokens']}，"
            f"email_verifications={db_res['email_verifications']}，"
            f"job_events={db_res['job_events']}，旧导出文件={exp_removed}"
        )


if __name__ == "__main__":
    main()
