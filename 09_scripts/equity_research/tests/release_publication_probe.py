"""Retain digests of the representative publication consumed by a completed short review."""
import hashlib
import json

from test_short_assessment import ShortAssessmentTests


def main():
    name = "test_real_priority_admission_and_typed_publication_complete_without_validation_mocks"
    case = ShortAssessmentTests(name)
    try:
        case.setUp()
        getattr(case, name)()
        paths = {
            "decision": "04_research/company_research/daily_decision.json",
            "text": "07_automation/email_briefs/daily_email_brief.txt",
            "html": "07_automation/email_briefs/daily_email_brief.html",
        }
        result = {}
        for kind, relative in paths.items():
            data = (case.root / relative).read_bytes()
            if not data:
                raise ValueError(f"representative_publication_missing:{kind}")
            result[kind] = hashlib.sha256(data).hexdigest()
        print(json.dumps(result, sort_keys=True))
    finally:
        case.doCleanups()


if __name__ == "__main__":
    main()
