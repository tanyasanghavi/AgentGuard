import json
from pathlib import Path

def build(report,draft,evaluation=None):
    data=json.dumps(dict(report=report,draft=draft,evaluation=evaluation),ensure_ascii=True).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')
    return (Path(__file__).with_name('dashboard.html')).read_text(encoding='utf-8').replace('__INITIAL_DATA__',data)
