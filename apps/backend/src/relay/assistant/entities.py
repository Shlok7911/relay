"""Organisational entity questions.

This module decides when a question is about a person, role, department, or
vendor, and it formats an answer from evidence the workspace already retrieved.
It does not look up a fixed directory and it does not treat an earlier assistant
reply as a source.
"""

from __future__ import annotations

import re

from relay.assistant.schemas import EvidencePack
from relay.knowledge.terms import content_tokens

_METRIC = re.compile(
    r"\b(?:how many|how much|total|sum of|headcount|count of)\b",
    re.IGNORECASE,
)
_APPROVAL = re.compile(
    r"\bwho\s+(?:can|must|should|has to)\s+approve\b",
    re.IGNORECASE,
)
_WHO = re.compile(
    r"\bwho(?:'s|\s+is|\s+are)\s+(?:our\s+|the\s+|a\s+|an\s+)?(.+?)\s*\??$",
    re.IGNORECASE,
)
_WHO_DOES = re.compile(
    r"\bwho\s+(?:handles|leads|runs|owns|manages|heads)\s+(.+?)\s*\??$",
    re.IGNORECASE,
)
_PROFILE = re.compile(
    r"\bwho(?:'s|\s+is|\s+are)\b|\bwho\s+(?:handles|leads|runs|owns|manages|heads)\b|\b(?:department|hr|procurement)\s+lead\b",
    re.IGNORECASE,
)
_EXECUTIVE = re.compile(
    r"\bwho(?:'s|\s+is|\s+are)\s+(?:our\s+|the\s+)?(?P<role>ceo|cfo|coo|chief executive(?: officer)?)\b",
    re.IGNORECASE,
)
_ROLE_NAME = re.compile(
    r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\s+is\s+the\s+(?:current\s+)?(?P<role>ceo|cfo|coo|chief executive(?: officer)?)\b"
    r"|\b(?:ceo|cfo|coo|chief executive(?: officer)?)\s*(?:is|:)\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\b"
)
_NOT_A_PERSON = re.compile(r"\b(?:office|department|team|committee|function|approver)\b", re.IGNORECASE)
_PRONOUN = re.compile(
    r"\b(?:she|he|her|hers|him|his|they|them|their)\b"
    r"|\b(?:that|this)\s+(?:person|policy|department|document|vendor|one)\b"
    r"|\b(?:the|that)\s+previous\s+document\b",
    re.IGNORECASE,
)
_ATTRIBUTE = (
    ("email", re.compile(r"\be-?mails?\b", re.IGNORECASE)),
    ("phone", re.compile(r"\b(?:phones?|telephones?|mobiles?)\b", re.IGNORECASE)),
    ("department", re.compile(r"\bdepartments?\b", re.IGNORECASE)),
    ("title", re.compile(r"\b(?:job titles?|titles?|roles?)\b", re.IGNORECASE)),
    ("manager", re.compile(r"\b(?:managers?|reports to|reporting line)\b", re.IGNORECASE)),
)
_EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?:\+\d|\(\d{2,}|\b\d{3}[-.\s]\d{3}[-.\s]\d{3,}\b)")
_NAME = re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b")
_HEAD_KEYS = ("departmenthead", "relationshipowner")
_NAME_KEYS = ("employeename", "fullname", "staffname", "name")
_TITLE_KEYS = ("jobtitle", "title", "contactrole", "rolefamily", "role")
_DEPT_KEYS = ("department", "departmentname", "businessunit")
_MANAGER_KEYS = ("manager", "managerid", "reportsto")
_EMAIL_KEYS = ("email", "workemail", "emailaddress")
_PHONE_KEYS = ("phone", "telephone", "mobile", "workphone")
_ROLE_WORDS = re.compile(
    r"\b(?:lead|head|manager|owner|director|procurement|hr|finance|vendor|culture)\b",
    re.IGNORECASE,
)
_HR = re.compile(r"\bhr\b|human resources|people\s*(?:&|and)\s*culture", re.IGNORECASE)
_CONFLICT = "\x00conflict"
_PROCUREMENT = re.compile(r"\bprocurement\b", re.IGNORECASE)
_ROLE_DEPARTMENT = re.compile(
    r"\bwhich\s+department\b.*\b(?:belong|belongs|part of)\b",
    re.IGNORECASE,
)


def latest_clause(question: str) -> str:
    text = question.strip()
    for marker in ("\nLatest question:", "\nFollow-up:", "\nUser clarification:"):
        if marker in text:
            text = text.split(marker, 1)[1].strip()
    return text


_CONTACT = re.compile(r"\b(?:e-?mails?|phones?|telephones?)\b", re.IGNORECASE)
_ROLE_WORD = re.compile(
    r"\b(?P<role>ceo|cfo|coo|chief executive(?: officer)?)\b",
    re.IGNORECASE,
)


def executive_contact_gap(question: str, pack: EvidencePack) -> str | None:
    """An executive's contact detail is absent unless a record actually contains it."""

    clause = latest_clause(question)
    if _CONTACT.search(clause) is None:
        return None
    match = _ROLE_WORD.search(clause)
    if match is None:
        return None
    role = match.group("role")
    label = "CEO" if role.lower().startswith("chief executive") else role.upper()
    attribute = "email" if re.search(r"e-?mail", clause, re.IGNORECASE) else "phone number"
    if attribute == "email" and _email_for_role(pack, label):
        return None
    return (
        f"The available records do not establish the current {label}'s {attribute}. "
        "A job title, a document owner, or an organisational unit is not that contact detail."
    )


def _email_for_role(pack: EvidencePack, role: str) -> str | None:
    documents = pack.documents
    if documents is None:
        return None
    for item in documents.items:
        if role.lower() not in item.excerpt.lower():
            continue
        found = _EMAIL.search(item.excerpt)
        if found and _NOT_A_PERSON.search(item.excerpt[max(0, found.start() - 40): found.end() + 40]) is None:
            return found.group(0)
    return None


def executive_role(question: str) -> str | None:
    """The role a question asks to name. Document ownership is not that person."""

    match = _EXECUTIVE.search(latest_clause(question))
    if match is None:
        return None
    role = match.group("role").lower()
    if role.startswith("chief executive"):
        return "CEO"
    return role.upper()


def role_identity_answer(question: str, pack: EvidencePack) -> str | None:
    """Name the person who holds a role, or say the name is not in the records."""

    role = executive_role(question)
    if role is None:
        return None
    named = _role_holder(pack, role)
    if named:
        return f"{named} is the {role}."
    searched = pack.structured is not None and pack.structured.status not in {"", "no_data"}
    if searched and pack.documents is not None and pack.documents.items:
        return (
            f"Neither the available documents nor the structured records establish the name of the current {role}. "
            "A document owner or an approval responsibility is not that person's name."
        )
    if pack.documents is not None and pack.documents.items:
        return (
            f"The available documents do not establish the name of the current {role}. "
            "A document owner or an approval responsibility is not that person's name."
        )
    if searched:
        return f"The structured records do not establish the name of the current {role}."
    return f"The available records do not establish the name of the current {role}."


def _role_holder(pack: EvidencePack, role: str) -> str | None:
    if pack.structured is not None:
        for row in pack.structured.rows:
            values = [str(value).strip() for value in row.values() if value is not None and str(value).strip()]
            holds = any(
                value.lower() == role.lower() or (role == "CEO" and value.lower() in {"ceo", "chief executive officer"})
                for value in values
            )
            if not holds:
                continue
            for value in values:
                if _NAME.fullmatch(value) and not _NOT_A_PERSON.search(value):
                    return value
    blob = _evidence_text(pack)
    for match in _ROLE_NAME.finditer(blob):
        name = match.group(1) or match.group(3)
        window = match.group(0).lower()
        if not name or _NOT_A_PERSON.search(name):
            continue
        if role.lower() in window or (role == "CEO" and "chief executive" in window):
            return name.strip()
    return None


def is_profile_question(question: str) -> bool:
    clause = latest_clause(question)
    if _METRIC.search(clause) or _APPROVAL.search(clause):
        return False
    return _PROFILE.search(clause) is not None


def is_role_membership_question(question: str) -> bool:
    """Which department a job title belongs to. That is not a department-name filter."""

    clause = latest_clause(question)
    if _METRIC.search(clause) or _APPROVAL.search(clause):
        return False
    return _ROLE_DEPARTMENT.search(clause) is not None


def pronoun_reference(question: str) -> bool:
    return _PRONOUN.search(latest_clause(question)) is not None


def attribute_of_subject(question: str) -> bool:
    """True for a rewritten reference such as 'department of Priya Nair'."""

    return bool(
        re.match(
            r"^(?:e-?mail address|e-?mails?|phones?|departments?|titles?|managers?) of \S+",
            latest_clause(question).strip(),
            re.IGNORECASE,
        )
    )


def requested_attribute(question: str) -> str | None:
    clause = latest_clause(question)
    for name, pattern in _ATTRIBUTE:
        if pattern.search(clause):
            return name
    return None


def entity_subject(question: str) -> str | None:
    clause = latest_clause(question).strip().rstrip("?")
    match = _WHO.search(clause) or _WHO_DOES.search(clause)
    if match is None:
        return None
    subject = re.sub(r"^(?:our|the|a|an)\s+", "", match.group(1).strip(), flags=re.IGNORECASE)
    subject = subject.strip(" .")
    return subject or None


def looks_like_role(label: str | None) -> bool:
    return bool(label and _ROLE_WORDS.search(label))


def entity_document_query(question: str) -> str | None:
    """A second document search aimed at the role, not at a fixed directory."""

    clause = latest_clause(question)
    if attribute_of_subject(clause):
        return f"{clause} department head organization"
    if not is_profile_question(clause) and not (requested_attribute(clause) and pronoun_reference(clause)):
        return None
    if is_profile_question(clause) and _HR.search(clause):
        return "People and Culture department head organization"
    if is_role_membership_question(clause) or (is_profile_question(clause) and _PROCUREMENT.search(clause)):
        return "process owner job title department"
    subject = entity_subject(clause) or clause
    return f"{subject} role title department"


def planner_question(question: str) -> str:
    """Ask the existing planner for a row lookup. The hint is not a person directory."""

    clause = latest_clause(question)
    profile = is_profile_question(clause)
    membership = is_role_membership_question(clause)
    if not profile and not membership and requested_attribute(clause) is None:
        return question
    attribute = requested_attribute(clause)
    if membership:
        hint = (
            "Record lookup: this asks which department a job title belongs to. "
            "Filter the employee dataset on the job title, not on the department. "
            "A functional name such as procurement is not a department unless the question calls it a department "
            "or that exact name is a department value in the catalog. "
            "Select the job title and the department. Do not invent a department value. Keep every matching row."
        )
        return question.strip() + "\n" + hint
    if attribute == "department":
        hint = (
            "Record lookup: return the department for the named person. "
            "Prefer the department dataset filtered by its head column to that person, and select the department name. "
            "Do not count employees. Do not invent a column."
        )
        return question.strip() + "\n" + hint
    if profile and _HR.search(clause):
        hint = (
            "Record lookup: this asks for the HR or People & Culture department lead. "
            "Filter the department dataset to that department and select the department and its head. "
            "Do not count employees and do not filter a job title by the letters HR. "
            "Do not invent a column. Return the matching department row."
        )
    elif profile and _PROCUREMENT.search(clause):
        hint = (
            "Record lookup: procurement is a function and a job title, not a department name. "
            "Filter the employee dataset on the job title. Do not add a department filter for that function. "
            "Select the name, job title, and department columns that exist. "
            "Do not count the rows. Keep every matching name. "
            "A department head does not become the process owner."
        )
    else:
        hint = (
            "Record lookup: return the matching person, department, or vendor rows. "
            "Select name, job title, department, manager, email, and phone columns when they exist. "
            "Do not aggregate this into a count. Do not invent a column the catalog does not have. "
            "If several people match and the question does not name one of them, keep every match."
        )
    return question.strip() + "\n" + hint


def ambiguous_people_question(pack: EvidencePack) -> str | None:
    """Ask which person when the rows name more than one and no single head is identified."""

    rows = _rows(pack)
    if is_role_membership_question(pack.question):
        departments = _column_values(rows, _DEPT_KEYS)
        if len(departments) == 1:
            return None
        if len(departments) > 1:
            return f"Those employees are not in one department: {', '.join(departments[:8])}."
        return None
    if not is_profile_question(pack.question):
        return None
    employees = _employee_names(rows)
    if len(employees) > 1:
        listed = ", ".join(employees[:8])
        role = _role_sentence(pack)
        if role and _NOT_A_PERSON.search(role):
            role = ""
        prefix = f"{role} " if role else ""
        return f"{prefix}Several people match that question: {listed}. Which person do you mean?"
    heads = _column_values(rows, _HEAD_KEYS)
    if len(heads) == 1 or _table_head(pack):
        return None
    names = _people(rows)
    if len(names) <= 1:
        return None
    listed = ", ".join(names[:8])
    role = _role_sentence(pack)
    prefix = f"{role} " if role else ""
    return f"{prefix}Several people match that question: {listed}. Which person do you mean?"


def refine_entity_answer(question: str, answer: str, pack: EvidencePack, *, kind: str) -> tuple[str, tuple[str, ...]]:
    """Keep the answer on the latest question and on values present in this turn's evidence."""

    from relay.assistant.consistency import population_discrepancy

    discrepancy = population_discrepancy(pack)
    if discrepancy:
        return discrepancy, ("population_discrepancy",)
    named_role = role_identity_answer(question, pack)
    if named_role:
        note = "role_identity" if " is the " in named_role else "role_unknown"
        return named_role, (note,)
    sentence = department_head_sentence(question, pack)
    if sentence:
        return sentence, ("department_head",)
    several = several_department_heads(question, pack)
    if several:
        return several, ("ambiguous_entity",)
    if kind == "structured_follow_up" or (kind == "clarification" and not is_profile_question(question)):
        return answer, ()
    shared = _shared_department_sentence(pack) if is_role_membership_question(question) else ""
    if shared:
        return shared, ("role_department",)
    clarification = ambiguous_people_question(pack)
    if clarification and is_profile_question(question):
        return clarification, ("ambiguous_entity",)
    notes: list[str] = []
    text = answer.strip()
    evidence = _evidence_text(pack)
    cleaned, removed = _drop_unverified_contacts(text, evidence)
    if removed:
        notes.append("removed_unverified_contact")
        text = cleaned
    trimmed = _drop_unasked_gaps(question, text)
    if trimmed != text:
        notes.append("omitted_unasked_gap")
        text = trimmed
    attribute = requested_attribute(question)
    if attribute and (pronoun_reference(question) or kind == "reference"):
        narrowed = _attribute_answer(attribute, pack, question)
        if narrowed and narrowed != text:
            notes.append("attribute_scope")
            return narrowed, tuple(notes)
    if is_profile_question(question) and _thin_profile(text):
        profile = profile_from_evidence(pack, question)
        if profile and profile != text:
            notes.append("entity_profile")
            return profile, tuple(notes)
    if kind == "independent" and not _addresses(text, question, pack):
        grounded = profile_from_evidence(pack, question) if is_profile_question(question) else ""
        if not grounded and not is_profile_question(question):
            grounded = _overlapping_sentences(pack, question)
        if grounded:
            notes.append("latest_question_scope")
            return grounded, tuple(notes)
    return text, tuple(notes)


def established_person(question: str, answer: object | None) -> str | None:
    """A single person named by this turn's rows or an organisation table. Prose is not a source."""

    if answer is None or not is_profile_question(question):
        return None
    structured = getattr(answer, "structured_evidence", None)
    rows = tuple(row for row in (getattr(structured, "rows", ()) or ()) if isinstance(row, dict))
    employees = _employee_names(rows)
    if len(employees) > 1:
        return None
    if len(employees) == 1:
        return employees[0]
    head = _single(_column_values(rows, _HEAD_KEYS))
    if head:
        return head
    documents = getattr(answer, "document_evidence", None)
    if documents is None:
        return None
    pack = EvidencePack(question=question, route="documents", documents=documents)
    return _table_head(pack) or None


def department_head_sentence(question: str, pack: EvidencePack) -> str:
    """One department-head row. The sentence uses only that row."""

    if not _asks_department_head(question):
        return ""
    rows = _rows_for_named_department(question, _rows(pack))
    departments = _column_values(rows, _DEPT_KEYS)
    heads = _column_values(rows, _HEAD_KEYS)
    if len(departments) == 1 and len(heads) == 1:
        return f"{heads[0]} is the department head for {departments[0]}."
    return ""


def several_department_heads(question: str, pack: EvidencePack) -> str:
    """Ask which department when the rows name more than one head and the question does not."""

    if not _asks_department_head(question):
        return ""
    rows = _rows(pack)
    if _named_department_value(question, _column_values(rows, _DEPT_KEYS)):
        return ""
    pairs = _department_head_pairs(rows)
    if len(pairs) <= 1:
        return ""
    listed = "; ".join(f"{head} for {department}" for department, head in pairs[:8])
    return f"There are several department heads, so which department do you mean? {listed}."


def department_head_options(pack: EvidencePack) -> tuple[str, ...]:
    return tuple(department for department, _head in _department_head_pairs(_rows(pack)))


def department_head_names(pack: EvidencePack) -> tuple[str, ...]:
    return tuple(head for _department, head in _department_head_pairs(_rows(pack)))


def focus_named_department_evidence(question: str, items: tuple) -> tuple:
    """Drop excerpts that do not name the requested department when another excerpt does."""

    phrase = _department_phrase(question)
    if not phrase or not _asks_department_head(question):
        return items
    folded = phrase.lower().replace("&", "and")
    matched = [
        item
        for item in items
        if folded in str(getattr(item, "excerpt", "")).lower().replace("&", "and")
    ]
    if not matched or len(matched) == len(items):
        return items
    matched_ids = {item.chunk_id for item in matched}
    return tuple(
        item if item.chunk_id in matched_ids else item.model_copy(update={"kept": False})
        for item in items
    )


def _department_phrase(question: str) -> str:
    match = re.search(r"\b(?:for|of)\s+(.+?)\s*$", latest_clause(question).strip().rstrip("?"), re.IGNORECASE)
    if match is None:
        return ""
    phrase = match.group(1).strip(" .")
    if not phrase or phrase.lower() in {"the company", "us", "our company"}:
        return ""
    return phrase


def _asks_department_head(question: str) -> bool:
    clause = latest_clause(question)
    if requested_attribute(clause) in {"email", "phone", "manager", "title"}:
        return False
    return (
        re.search(r"\bdepartment\s+heads?\b", clause, re.IGNORECASE) is not None
        or re.search(r"\bhr\s+lead\b", clause, re.IGNORECASE) is not None
    )


def _named_department_value(question: str, departments: tuple[str, ...]) -> str:
    folded = question.lower().replace("&", "and")
    matches = [item for item in departments if item.lower().replace("&", "and") in folded]
    if not matches:
        return ""
    return max(matches, key=len)


def _rows_for_named_department(question: str, rows: tuple[dict, ...]) -> tuple[dict, ...]:
    named = _named_department_value(question, _column_values(rows, _DEPT_KEYS))
    if not named:
        return rows
    kept = tuple(row for row in rows if named in " ".join(str(value) for value in row.values()))
    return kept or rows


def _department_head_pairs(rows: tuple[dict, ...]) -> tuple[tuple[str, str], ...]:
    pairs: list[tuple[str, str]] = []
    for row in rows:
        department = _single(_column_values((row,), _DEPT_KEYS))
        head = _single(_column_values((row,), _HEAD_KEYS))
        if department and head and (department, head) not in pairs:
            pairs.append((department, head))
    return tuple(pairs)


def profile_from_evidence(pack: EvidencePack, question: str) -> str:
    """A short profile using only identity fields and sentences in the evidence pack."""

    rows = _rows(pack)
    name = (
        _single(_column_values(rows, _HEAD_KEYS))
        or _table_head(pack)
        or _single(_people(rows))
        or _single(_names_in_text(_evidence_text(pack), question))
    )
    if not name:
        return ""
    title = _single(_column_values(rows, _TITLE_KEYS))
    department = _single(_column_values(rows, _DEPT_KEYS)) or _department_near(name, pack)
    if not title and name in {_single(_column_values(rows, _HEAD_KEYS)), _table_head(pack)}:
        title = "Department head"
    email = _single(_column_values(rows, _EMAIL_KEYS)) or _single(tuple(_EMAIL.findall(_evidence_text(pack))))
    phone = _single(_column_values(rows, _PHONE_KEYS)) or _single(_phones(_evidence_text(pack)))
    manager = _single(_column_values(rows, _MANAGER_KEYS))
    if manager and manager.upper().startswith("EMP-"):
        manager = ""
    responsibilities = _responsibility_lines(name, pack)
    heading_role = ", ".join(part for part in (title, department) if part)
    heading = f"**{name}**" if not heading_role else f"**{name} — {heading_role}**"
    intro_role = title or "recorded contact"
    if department and title:
        role = title[0].lower() + title[1:] if len(title) > 1 and title[0].isupper() and title[1].islower() else title
        intro = f"{name} is the {role} for {department}."
    elif department:
        intro = f"{name} is recorded against {department}."
    elif title:
        intro = f"{name} is recorded as {intro_role}."
    else:
        intro = f"{name} is the person named in the company records for this question."
    lines = [heading, "", intro]
    contact: list[str] = []
    if email:
        contact.append(f"- Email: {email}")
    if phone:
        contact.append(f"- Phone: {phone}")
    if department:
        contact.append(f"- Department: {department}")
    if contact:
        lines.extend(["", "**Contact information**", *contact])
    if manager:
        lines.extend(["", f"Reports to: {manager}."])
    if responsibilities:
        lines.extend(["", "**Responsibilities**", *[f"- {item}" for item in responsibilities]])
    return "\n".join(lines).strip()


def _attribute_answer(attribute: str, pack: EvidencePack, question: str) -> str:
    subject = (
        _single(_people(_rows(pack)))
        or _single(_column_values(_rows(pack), _HEAD_KEYS))
        or _table_head(pack)
        or entity_subject(question)
        or _subject_from_scope(pack.scope_note)
        or "that person"
    )
    if attribute == "email":
        found = _one_value(_column_values(_rows(pack), _EMAIL_KEYS), tuple(_EMAIL.findall(_evidence_text(pack))))
        label = "email address"
    elif attribute == "phone":
        found = _one_value(_column_values(_rows(pack), _PHONE_KEYS), _phones(_evidence_text(pack)))
        label = "phone number"
    elif attribute == "department":
        found = _one_value(
            _column_values(_rows(pack), _DEPT_KEYS),
            (_department_in_table(subject, pack), _department_near(subject, pack)),
        )
        label = "department"
    elif attribute == "title":
        found = _single(_column_values(_rows(pack), _TITLE_KEYS))
        label = "title"
    else:
        found = _single(_column_values(_rows(pack), _MANAGER_KEYS))
        label = "manager"
        if found and found.upper().startswith("EMP-"):
            found = ""
    if found == _CONFLICT:
        return f"The company records do not agree on the {label} for {subject}."
    if found:
        return f"The {label} for {subject} is {found}."
    article = "an" if label[:1].lower() in {"a", "e", "i", "o", "u"} else "a"
    return f"The available company records do not include {article} {label} for {subject}."


def _addresses(answer: str, question: str, pack: EvidencePack) -> bool:
    if content_tokens(question) & content_tokens(answer):
        return True
    if is_profile_question(question):
        blob = answer.lower()
        return any(name.lower() in blob for name in _people(_rows(pack)))
    return not content_tokens(question)


def _thin_profile(answer: str) -> bool:
    if len(answer.split()) > 45 or "**" in answer:
        return False
    lowered = answer.lower()
    return "department" not in lowered and "email" not in lowered and "phone" not in lowered


def _drop_unasked_gaps(question: str, answer: str) -> str:
    if not is_profile_question(question) or requested_attribute(question):
        return answer
    kept: list[str] = []
    for line in answer.splitlines():
        lowered = line.lower()
        if any(phrase in lowered for phrase in ("not specified", "not established", "not included", "could not be")) and any(
            word in lowered for word in ("email", "phone", "responsib", "reporting")
        ):
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def _role_sentence(pack: EvidencePack) -> str:
    if pack.documents is None:
        return ""
    for item in pack.documents.items:
        if not item.kept:
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", " ".join(item.excerpt.split())):
            if re.search(r"\b(?:process owner|head of procurement)\b", sentence, re.IGNORECASE):
                match = re.search(r"\b(?:process owner|head of procurement)\b.*", sentence, re.IGNORECASE)
                return match.group(0).strip() if match else sentence.strip()
    return ""


def _drop_unverified_contacts(answer: str, evidence: str) -> tuple[str, bool]:
    removed = False
    text = answer
    corpus = evidence.lower()
    for email in _EMAIL.findall(answer):
        if email.lower() not in corpus:
            text = text.replace(email, "")
            removed = True
    for phone in _PHONE.findall(answer):
        if phone not in evidence and phone.replace(" ", "") not in evidence.replace(" ", ""):
            text = text.replace(phone, "")
            removed = True
    if not removed:
        return answer, False
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        text = "The available company records do not include that contact detail."
    return text, True


def _rows(pack: EvidencePack) -> tuple[dict, ...]:
    if pack.structured is None:
        return ()
    return tuple(row for row in pack.structured.rows if isinstance(row, dict))


def _column_values(rows: tuple[dict, ...], keys: tuple[str, ...]) -> tuple[str, ...]:
    wanted = {re.sub(r"[^a-z0-9]", "", key) for key in keys}
    blocked = {"departmentname", "filename", "datasetname", "tablename", "columnname"}
    found: list[str] = []
    for row in rows:
        for key, value in row.items():
            folded = re.sub(r"[^a-z0-9]", "", str(key).lower())
            if folded not in wanted or (folded == "name" and folded in blocked):
                continue
            if folded == "name" and any(token in str(key).lower() for token in ("file", "data", "table", "column", "department")):
                continue
            text = str(value or "").strip()
            if text and text.lower() not in {"none", "null", "nan"} and text not in found:
                found.append(text)
    return tuple(found)


def _employee_names(rows: tuple[dict, ...]) -> tuple[str, ...]:
    firsts = _column_values(rows, ("firstname", "first_name"))
    lasts = _column_values(rows, ("lastname", "last_name"))
    if not firsts or not lasts or len(firsts) != len(lasts):
        return ()
    names: list[str] = []
    for first, last in zip(firsts, lasts, strict=False):
        combined = f"{first} {last}"
        if combined not in names:
            names.append(combined)
    return tuple(names)


def _people(rows: tuple[dict, ...]) -> tuple[str, ...]:
    named = list(_column_values(rows, _HEAD_KEYS + _NAME_KEYS))
    firsts = _column_values(rows, ("firstname", "first_name"))
    lasts = _column_values(rows, ("lastname", "last_name"))
    if len(firsts) == 1 and len(lasts) == 1:
        combined = f"{firsts[0]} {lasts[0]}"
        if combined not in named:
            named.append(combined)
    elif firsts and lasts and len(firsts) == len(lasts):
        for first, last in zip(firsts, lasts, strict=False):
            combined = f"{first} {last}"
            if combined not in named:
                named.append(combined)
    people = [item for item in named if " " in item or item[:1].isupper()]
    return tuple(people)


def _names_in_text(text: str, question: str) -> tuple[str, ...]:
    wanted = content_tokens(question)
    found: list[str] = []
    for name in _NAME.findall(text):
        if name not in found and (not wanted or content_tokens(name) & wanted or _HR.search(question) or _PROCUREMENT.search(question)):
            found.append(name)
    if len(found) > 3:
        return ()
    return tuple(found)


def _department_in_table(name: str, pack: EvidencePack) -> str:
    if not name or pack.documents is None:
        return ""
    found: list[str] = []
    for item in pack.documents.items:
        if not item.kept:
            continue
        parsed = _markdown_table(item.excerpt)
        if parsed is None:
            continue
        header, rows = parsed
        dept_index = next(
            (
                index
                for index, cell in enumerate(header)
                if re.sub(r"[^a-z]", "", cell.lower()) in {"department", "departmentname"}
            ),
            None,
        )
        if dept_index is None:
            continue
        for row in rows:
            if name in " ".join(row) and dept_index < len(row):
                value = row[dept_index].strip()
                if value and value not in found:
                    found.append(value)
    return found[0] if len(found) == 1 else ""


def _department_near(name: str, pack: EvidencePack) -> str:
    if not name:
        return ""
    departments = _column_values(_rows(pack), _DEPT_KEYS)
    if len(departments) == 1:
        return departments[0]
    blob = _evidence_text(pack)
    for line in blob.splitlines():
        if name in line:
            for department in departments:
                if department in line:
                    return department
            if "People & Culture" in line or "People and Culture" in line:
                return "People & Culture"
    if _HR.search(pack.question) and "People & Culture" in blob:
        return "People & Culture"
    return ""


def _responsibility_lines(name: str, pack: EvidencePack) -> tuple[str, ...]:
    if pack.documents is None or not name:
        return ()
    lines: list[str] = []
    for item in pack.documents.items:
        if not item.kept or name not in item.excerpt:
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", " ".join(item.excerpt.split())):
            if name in sentence and _person_acts(sentence, name) and len(sentence.split()) <= 40 and sentence not in lines:
                lines.append(sentence.strip())
            if len(lines) == 3:
                return tuple(lines)
    return tuple(lines)


def _overlapping_sentences(pack: EvidencePack, question: str) -> str:
    if pack.documents is None:
        return ""
    wanted = content_tokens(question)
    chosen: list[str] = []
    for item in pack.documents.items:
        if not item.kept:
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", " ".join(item.excerpt.split())):
            if wanted and content_tokens(sentence) & wanted and sentence not in chosen:
                chosen.append(sentence.strip())
            if len(chosen) == 3:
                break
    return " ".join(chosen)


def _evidence_text(pack: EvidencePack) -> str:
    parts: list[str] = []
    if pack.documents is not None:
        parts.extend(item.excerpt for item in pack.documents.items if item.kept)
    for row in _rows(pack):
        parts.append(" ".join(f"{key} {value}" for key, value in row.items()))
    return "\n".join(parts)


def _table_head(pack: EvidencePack) -> str:
    if pack.documents is None:
        return ""
    found: list[str] = []
    for item in pack.documents.items:
        if not item.kept:
            continue
        parsed = _markdown_table(item.excerpt)
        if parsed is None:
            continue
        header, rows = parsed
        column = _head_index(header)
        if column is None:
            continue
        for row in _rows_for_question(pack.question, rows):
            if column < len(row):
                value = row[column].strip()
                if value and value not in found:
                    found.append(value)
    return found[0] if len(found) == 1 else ""


def _markdown_table(excerpt: str) -> tuple[list[str], list[list[str]]] | None:
    lines = [line.strip() for line in excerpt.splitlines() if line.strip().startswith("|")]
    if len(lines) < 3 or not re.search(r"-{3,}", lines[1]):
        return None
    header = [part.strip() for part in lines[0].strip("|").split("|")]
    rows = []
    for line in lines[2:]:
        cells = [part.strip() for part in line.strip("|").split("|")]
        if any(cell and set(cell) - set("-: ") for cell in cells):
            rows.append(cells)
    if len(header) < 2 or not rows:
        return None
    return header, rows


def _head_index(header: list[str]) -> int | None:
    for index, cell in enumerate(header):
        folded = re.sub(r"[^a-z]", "", cell.lower())
        if folded in {"head", "departmenthead", "owner"}:
            return index
    return None


def _rows_for_question(question: str, rows: list[list[str]]) -> list[list[str]]:
    if _HR.search(question):
        matched = [row for row in rows if any("people" in cell.lower() for cell in row)]
        if matched:
            return matched
    if _PROCUREMENT.search(question):
        matched = [row for row in rows if any("procurement" in cell.lower() for cell in row)]
        if matched:
            return matched
    wanted = content_tokens(question)
    return [row for row in rows if wanted and content_tokens(" ".join(row)) & wanted]


def _subject_from_scope(note: str) -> str:
    match = re.search(r"Subject:\s*([^.\n]+)", note or "")
    return match.group(1).strip() if match else ""


def _phones(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(match.group(0) for match in _PHONE.finditer(text)))


def _shared_department_sentence(pack: EvidencePack) -> str:
    rows = _rows(pack)
    departments = _column_values(rows, _DEPT_KEYS)
    if len(departments) != 1:
        if len(departments) > 1:
            return f"Those employees are not in one department: {', '.join(departments[:8])}."
        return ""
    titles = _column_values(rows, _TITLE_KEYS)
    if len(titles) == 1:
        title = titles[0] if titles[0].lower().endswith("s") else f"{titles[0]}s"
    else:
        title = "The matching employees"
    return f"{title} belong to {departments[0]}."


def _person_acts(sentence: str, name: str) -> bool:
    if re.match(rf"{re.escape(name)}\b", sentence.strip()):
        return True
    return (
        re.search(
            rf"\b{re.escape(name)}\s+(?:is|owns|handles|leads|manages|approves|runs)\b",
            sentence,
            re.IGNORECASE,
        )
        is not None
    )


def _one_value(*groups: tuple[str, ...] | list[str]) -> str:
    found: list[str] = []
    for group in groups:
        for item in group:
            text = str(item or "").strip()
            if text and text not in found:
                found.append(text)
    if len(found) > 1:
        return _CONFLICT
    return found[0] if found else ""


def _single(values: tuple[str, ...] | list[str]) -> str:
    cleaned = tuple(dict.fromkeys(item.strip() for item in values if item and item.strip()))
    if len(cleaned) == 1:
        return cleaned[0]
    return ""
