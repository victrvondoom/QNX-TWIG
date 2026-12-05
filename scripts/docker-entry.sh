#!/bin/sh
# Entry point of the Docker image (see Dockerfile).
#   judge   [--no-tests]   run every claim, write results/judge/SCORECARD.md (default)
#   console [--no-ask]     the live console with an experiment waiting for approval
#   sh                     a shell in the repository
set -e
export TWIG_GITHUB_TOKEN=        # the image never publishes anything
cmd=${1:-judge}; [ $# -gt 0 ] && shift
case "$cmd" in
    judge)   exec python3 scripts/judge.py "$@" ;;
    # inside the container the server must listen on all interfaces so -p can reach it;
    # publish it on the host's loopback only: -p 127.0.0.1:8765:8765
    console) TWIG_BIND=0.0.0.0 exec python3 scripts/console_demo.py "$@" ;;
    sh|bash) exec sh "$@" ;;
    *) echo "usage: docker run twig [judge|console|sh]" >&2; exit 2 ;;
esac
