# shellcheck shell=bash
# ci_pick: the ONE way a ci-v2.yml test step asks ci_select.py which of its files are selected
# (copied from fleet-skills #1014, the Reader 6528371108: a selector error must FAIL LOUD, never read as "not selected").
#
# Every selected step does:
#   . "$GITHUB_WORKSPACE/.github/scripts/ci_pick.sh" || exit 1
#   if ci_pick --ext .py --cwd . tests/test_x.py; then python3 -m pytest ... $CI_T -q; else echo "skip: ..."; fi
#
# ci_pick runs `ci_select.py filter "$@"` in the step's OWN shell (a function, never inside the caller's $(...)), so:
#   filter exit 0  -> CI_T=<the selected files>; returns 0 (the step runs them)
#   filter exit 3  -> the explicit EMPTY selection (ci_select.py cmd_filter); CI_T=''; returns 1 (the step skips itself)
#   ANY other exit -> a crash (1), an argument error (2), a missing interpreter or script (126/127/2), a signal:
#                     one ::error naming the call and its exit, then `exit 1` ENDS THE STEP RED. Never a skip.
#   exit 0 with empty output is also an error (filter prints its selection or exits 3; silence is a bug).
# CI_SELECT_PY overrides the selector's path (tests/test_ci_select.py points it at fakes); default is the checkout's.
ci_pick() {
  local rc=0 out
  out=$(python3 "${CI_SELECT_PY:-$GITHUB_WORKSPACE/.github/scripts/ci_select.py}" filter "$@") || rc=$?
  case "$rc" in
    0)
      if [ -z "$out" ]; then
        echo "::error title=⛔ SELECTOR ERROR (empty selection with exit 0)::ci_select.py filter $* printed nothing and exited 0; a selector error is never a skip"
        exit 1
      fi
      CI_T=$out
      return 0 ;;
    3)
      CI_T=
      return 1 ;;
    *)
      echo "::error title=⛔ SELECTOR ERROR (exit $rc)::ci_select.py filter $* exited $rc (job ${GITHUB_JOB:-?}); only exit 3 means not selected, so this step FAILS"
      exit 1 ;;
  esac
}
