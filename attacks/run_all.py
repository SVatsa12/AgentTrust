from .harness import TESTS, run


def main() -> int:
    results = [run(scenario) for scenario in TESTS]
    passed = results.count(0)
    print(f"\nCombined: {'PASS' if passed == len(results) else 'FAIL'} ({passed}/{len(results)} scenarios)")
    return int(passed != len(results))


if __name__ == "__main__":
    raise SystemExit(main())
