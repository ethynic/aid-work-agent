"""受信技能在首次访问业务数据库前显式调用，不参与无数据库命令的启动。"""


def ensure_db_pool() -> None:
    """技能子进程不继承父进程的连接池；建池失败由调用方按业务语义处理。"""
    from src.db.database import get_postgres_pool, init_postgres_pool

    if get_postgres_pool() is None:
        init_postgres_pool()
