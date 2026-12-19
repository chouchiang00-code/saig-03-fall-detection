"""使用临时目录检验本项目 SQLite 读写。按 README 准备依赖及所需权重后单独运行。"""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import sqlite3


def check(tmp):
    os.environ["SAIG_DATA_ROOT"] = str(tmp)
    from storage import Store
    store = Store(tmp)
    sid = store.add_source('测试','合成',[],[])['source']
    store.open_run(sid, 'test', 'single', None, {'threshold':0.3})
    store.close_run('test','已完成',1)
    assert Store(tmp).result('test')['params']['threshold'] == 0.3
    with closing(sqlite3.connect((tmp / "fall03.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchone() is None


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("请勿使用 Python 优化模式执行检查。")
    with TemporaryDirectory() as directory:
        check(Path(directory))
    print("SQLite 03 临时库读写、重读和完整性检查通过")
