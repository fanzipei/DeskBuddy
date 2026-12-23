"""Exercise DeskBuddy's WeChat news relay using temporary data."""
from pathlib import Path
import os
import sys
import tempfile

root=Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
sys.dont_write_bytecode=True
with tempfile.TemporaryDirectory(prefix='desk-wechat-news-tests-') as directory:
    os.environ['CALENDAR_PET_DATA']=str(Path(directory)/'isolated-data')
    import pytest
    raise SystemExit(pytest.main(['-q','-p','no:cacheprovider','--import-mode=importlib',
        '--basetemp',str(Path(directory)/'pytest-temp'),str(root/'tests/wechat_news_integration.py')]))
