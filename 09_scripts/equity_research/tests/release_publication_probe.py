"""Exercise the real generation switch, pin artifacts, and validate both rendered bodies."""
import hashlib
import json

from test_short_assessment import ShortAssessmentTests


def main():
    from create_daily_decision_and_brief import publish_decision_artifacts
    from decision_publication import DECISION, HTML, TEXT, snapshot_paths, verify
    from short_assessment import _validated_publication

    name = "test_real_priority_admission_and_typed_publication_complete_without_validation_mocks"
    case = ShortAssessmentTests(name)
    try:
        case.setUp()
        getattr(case, name)()
        decision = json.loads((case.root / DECISION).read_bytes())
        text, html = ((case.root / member).read_text(encoding="utf-8") for member in (TEXT, HTML))
        generation = publish_decision_artifacts(case.root, decision, "Release fixture report", text, html,
                                                {"cycle_date": decision["cycle_date"]})
        manifest = verify(case.root)
        if manifest["generation"] != generation or manifest["kind"] != "decision":
            raise ValueError("representative_publication_generation_mismatch")
        if _validated_publication(case.root, case.moment("09:35")) != decision:
            raise ValueError("representative_publication_validation_mismatch")
        members = {"decision": DECISION, "text": TEXT, "html": HTML}
        pinned = snapshot_paths(case.root, members.values())
        result = {"generation": generation}
        for name, member in members.items():
            data = pinned[member].read_bytes()
            checksum = hashlib.sha256(data).hexdigest()
            if not data or checksum != manifest["members"][member]:
                raise ValueError(f"representative_publication_mismatch:{name}")
            result[name] = checksum
        print(json.dumps(result, sort_keys=True))
    finally:
        case.doCleanups()


if __name__ == "__main__":
    main()
