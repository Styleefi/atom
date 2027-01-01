# post-path-guard 설치 훅의 모듈 실행 진입점 (python -m harness.post_path_guard)
"""`.claude/settings.json`의 SessionStart hook command가 이 모듈을 실행한다."""

import os
import sys

from harness.post_path_guard.install import run

sys.exit(run(os.environ))
