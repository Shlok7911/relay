from relay.ingestion.fingerprint import structural_fingerprint


def test_fingerprint_treats_normalized_headers_as_the_same_structure():
    original = structural_fingerprint([("Employees", ["Staff Code", "Org Unit"])])
    reordered = structural_fingerprint([("employees", ["org_unit", "staff code"])])
    renamed = structural_fingerprint([("Employees", ["Employee Code", "Org Unit"])])
    added = structural_fingerprint([("Employees", ["Staff Code", "Org Unit", "Grade"])])

    assert original == reordered
    assert original != renamed
    assert original != added
    assert len(original) == 64
