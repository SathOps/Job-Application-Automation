#!/usr/bin/env bash
# Build and check your resumes from data/profile.yaml.
#   ./resume.sh                 build all 8 resumes into resumes/, then score them
#   ./resume.sh watch           rebuild + re-score every time you save profile.yaml
#   ./resume.sh refresh         download current job descriptions for the keyword statistics
#   ./resume.sh check ai_ml_engineer --jd job.txt    score one resume against one job posting
#   ./resume.sh --help          everything else
set -euo pipefail
cd "$(dirname "$0")/backend"
uv sync --python 3.12 -q
exec uv run python -m app.resume "$@"
