"""Run cross-app WeChat news tests with the calendar project's Python environment."""
from pathlib import Path
import os
import sys
import tempfile

root=Path(__file__).resolve().parents[1]
calendar=root.parent/'桌面日历'
if not (calendar/'calendar_pet/wechat.py').is_file():
    raise SystemExit('需要同级桌面日历项目，以验证共享微信连接。')
sys.path.insert(0,str(calendar));sys.path.insert(0,str(root))
sys.dont_write_bytecode=True
with tempfile.TemporaryDirectory(prefix='desk-wechat-news-tests-') as directory:
    os.environ['CALENDAR_PET_DATA']=str(Path(directory)/'isolated-data')
    import pytest
    raise SystemExit(pytest.main(['-q','-p','no:cacheprovider','--import-mode=importlib',
        '--basetemp',str(Path(directory)/'pytest-temp'),str(root/'tests/wechat_news_integration.py')]))
