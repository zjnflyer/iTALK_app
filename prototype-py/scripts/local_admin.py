#!/usr/bin/env python3
"""Local ADMIN_JZ account helper for the iTALK SQLite prototype.

Usage (from prototype-py/):
    .venv/bin/python scripts/local_admin.py status
    .venv/bin/python scripts/local_admin.py seed
    .venv/bin/python scripts/local_admin.py reset-gesture  # 重新写入固定 Z 手势
    .venv/bin/python scripts/local_admin.py reset-guest    # 本地重测游客试玩

The app also auto-seeds the same ADMIN_JZ account at startup when
ITALK_LOCAL_ADMIN_BOOTSTRAP=1 (the local .env default).  The gesture is fixed
to the 9-grid Z shape (1→2→3→5→7→8→9) and admin login additionally requires
the backend-only ADMIN_TOKEN (2-step verification).  ``reset-gesture`` rewrites
that fixed Z gesture hash (it never clears it to a first-setup flow).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

PROTOTYPE_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = PROTOTYPE_DIR.parent
sys.path.insert(0, str(PROTOTYPE_DIR))

# Load the repo-root .env exactly like model_selection does.
try:
    sys.path.insert(0, str(REPO_ROOT))
    import model_selection  # noqa: F401
except Exception:
    # Lightweight fallback if model_selection cannot be imported.
    env_path = REPO_ROOT / ".env"
    if env_path.exists():
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                os.environ.setdefault(k.strip(), v.strip().strip("'\""))

from app import auth, db  # noqa: E402


def _admin_row():
    with db.get_conn() as conn:
        return conn.execute(
            "SELECT id, username, email, role, status, gesture_hash, created_at FROM accounts "
            "WHERE username IN ('ADMIN_JZ', 'ADMIN') ORDER BY (username = 'ADMIN_JZ') DESC LIMIT 1"
        ).fetchone()


def cmd_status() -> int:
    db.init_db()
    row = _admin_row()
    print(f"SQLite DB: {db.DB_PATH}")
    if row is None:
        print("ADMIN_JZ: 不存在（运行 seed 创建，或设置 ITALK_LOCAL_ADMIN_BOOTSTRAP=1 后启动服务）")
    else:
        print(f"ADMIN_JZ: id={row['id']} username={row['username']} role={row['role']} status={row['status']}")
        print(f"email={row['email']}  gesture={'固定 Z 字形已设置' if row['gesture_hash'] else '未设置（运行 seed 写入固定 Z）'}")
    print(f"ADMIN_TOKEN: {'已配置' if (os.getenv('ADMIN_TOKEN') or os.getenv('ITALK_ADMIN_TOKEN') or '').strip() else '未配置（管理员二步验证将不可用）'}")
    trial = auth.get_trial_status()
    print(
        f"trial: seats {trial['seats_taken']}/{trial['seat_limit']} "
        f"remaining={trial['seats_remaining']} signup_open={trial['signup_open']}"
    )
    return 0


def cmd_seed() -> int:
    os.environ["ITALK_LOCAL_ADMIN_BOOTSTRAP"] = "1"
    db.init_db()
    auth.ensure_local_admin()
    row = _admin_row()
    print("ADMIN_JZ 已就绪" if row else "ADMIN_JZ 创建失败")
    if row:
        print(f"id={row['id']} username={row['username']} email={row['email']}")
        print("登录页输入 ADMIN_JZ，画固定 Z 字形手势（1→2→3→5→7→8→9），再输入 ADMIN_TOKEN。")
    return 0 if row else 1


def cmd_reset_gesture() -> int:
    db.init_db()
    row = _admin_row()
    if row is None:
        print("ADMIN_JZ 不存在，请先运行 seed。")
        return 1
    gesture_hash, gesture_salt = auth.make_gesture_credentials(auth.ADMIN_Z_GESTURE)
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE accounts SET username = ?, role = 'admin', status = 'active', "
            "gesture_hash = ?, gesture_salt = ?, gesture_updated_at = ? WHERE id = ?",
            (auth.ADMIN_USERNAME, gesture_hash, gesture_salt, auth.iso(), row["id"]),
        )
        conn.commit()
    print("已把 ADMIN_JZ 手势重置为固定 Z 字形（1→2→3→5→7→8→9）。")
    return 0


def cmd_reset_guest() -> int:
    """Local-only: clear guest_trials + guest IP rate buckets so 游客试玩 can be retested."""
    db.init_db()
    with db.get_conn() as conn:
        conn.execute("DELETE FROM guest_trials")
        conn.execute("DELETE FROM rate_limits WHERE bucket LIKE 'guest-ip:%'")
        conn.commit()
    print("已清空本地 guest_trials 与游客 IP 频控，可重新试玩一次。")
    return 0


def main(argv: list[str]) -> int:
    cmd = (argv[1] if len(argv) > 1 else "status").strip().lower()
    if cmd == "status":
        return cmd_status()
    if cmd == "seed":
        return cmd_seed()
    if cmd in ("reset-gesture", "reset_gesture"):
        return cmd_reset_gesture()
    if cmd in ("reset-guest", "reset_guest"):
        return cmd_reset_guest()
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
