"""
faculties_data.py
The fixed Faculty > Department structure for the Materials section.

This is encoded directly in the app, not editable from the admin UI.
Only the course materials themselves (title/link/notes at creation,
link only afterward) are managed through the admin panel — the
faculties and departments below are fixed.
"""

import re

FACULTY_STRUCTURE = {
    "Administration and Management Sciences": [
        "Department of Banking and Finance",
        "Department of Business Administration",
        "Department of Cooperative and Rural Development",
        "Department of Industrial Relations and Personnel Management",
        "Department of Public Administration",
        "Department of Transport Management",
        "Department of Accounting",
    ],
    "Arts": [
        "Department of Foreign Languages (offers French, etc.)",
        "Department of History and Diplomatic Studies",
        "Department of Linguistics and Nigerian Languages (offers Yoruba, etc.)",
        "Department of Performing Arts (includes Performing Arts and Music)",
        "Department of Philosophy",
        "Department of Religious Studies (includes Christian Religious Studies and Islamic Studies)",
        "Department of English",
    ],
    "Education": [
        "History Education",
        "French Education",
        "Christian Religious Studies Education",
        "Islamic Studies Education",
        "Yoruba Education",
        "Social Studies Education",
        "Political Science Education",
        "Economics Education",
        "Geography Education",
        "Guidance and Counselling",
        "Educational Foundations",
        "Early Childhood and Nursery Education",
        "Educational Psychology",
        "Educational Management",
        "Business Education (Accounting option)",
        "Business Education (Secretarial Studies option)",
        "Human Kinetics (Physical Education)",
        "Health Education",
        "Biology Education",
        "Chemistry Education",
        "Physics Education",
        "Mathematics Education",
        "Computer Science Education",
        "Integrated Science Education",
        "English Education",
    ],
    "Law": [
        "Department of International Law and Jurisprudence",
        "Department of Private Law",
        "Department of Public Law",
        "Department of Commercial and Industrial Law",
    ],
    "Science": [
        "Department of Computer Sciences",
        "Department of Earth Sciences",
        "Department of Mathematical Sciences",
        "Department of Microbiology",
        "Department of Physics",
        "Department of Plant Science",
        "Department of Zoology and Environmental Biology",
        "Department of Chemical Sciences",
    ],
    "Social Science": [
        "Department of Economics",
        "Department of Geography",
        "Department of Mass Communication",
        "Department of Political Science",
        "Department of Sociology",
    ],
    "Basic Medical Science (BMS)": [
        "Department of Anatomy",
        "Department of Biochemistry",
        "Department of Chemical Pathology",
        "Department of Haematology and Blood Transfusion",
        "Department of Physiology",
    ],
    "Basic Clinical Sciences": [
        "Department of Chemical Pathology and Immunology",
        "Department of Haematology and Blood Transfusion",
        "Department of Medical Microbiology and Parasitology",
        "Department of Morbid Anatomy and Histopathology",
        "Department of Pharmacology and Therapeutics",
    ],
    "Clinical Sciences": [
        "Department of Anaesthesia",
        "Department of Community Medicine and Primary Care",
        "Department of Medicine",
        "Department of Obstetrics and Gynaecology",
        "Department of Ophthalmology",
        "Department of Paediatrics",
        "Department of Psychiatry",
        "Department of Radiology",
        "Department of Surgery",
    ],
    "Pharmacy": [
        "Department of Clinical Pharmacy and Biopharmacy",
        "Department of Pharmaceutical and Medicinal Chemistry",
        "Department of Pharmaceutics and Pharmaceutical Technology",
        "Department of Pharmacognosy",
        "Department of Pharmacology",
    ],
    "Agricultural Management and Rural Development": [
        "Department of Agricultural Economics",
        "Department of Agricultural Extension and Rural Development",
        "Department of Home Science and Hospitality Management",
        "Department of Agricultural Administration",
    ],
    "Agricultural Production and Renewable Resources": [
        "Department of Animal Production",
        "Department of Crop Production",
        "Department of Forestry and Wildlife Management",
        "Department of Fishery and Aquaculture",
    ],
    "Engineering": [
        "Department of Agricultural Engineering",
        "Department of Civil Engineering",
        "Department of Computer Engineering",
        "Department of Electrical and Electronic Engineering",
        "Department of Mechanical Engineering",
    ],
    "Environmental Studies": [
        "Department of Architecture",
        "Department of Building",
        "Department of Estate Management",
        "Department of Quantity Surveying",
        "Department of Urban and Regional Planning",
    ],
}

LEVELS = [100, 200, 300, 400, 500, 600]


def slugify(text):
    """Turn a name into a URL-safe slug, e.g. 'Basic Medical Science (BMS)' -> 'basic-medical-science-bms'."""
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")


# Built once at import time: a list of faculties, each with its
# departments, all pre-computed with slugs for fast lookup by URL.
FACULTIES = []
for _fname, _depts in FACULTY_STRUCTURE.items():
    FACULTIES.append(
        {
            "name": _fname,
            "slug": slugify(_fname),
            "departments": [{"name": d, "slug": slugify(d)} for d in _depts],
        }
    )


def get_faculty(faculty_slug):
    """Return the faculty dict matching a slug, or None."""
    for f in FACULTIES:
        if f["slug"] == faculty_slug:
            return f
    return None


def get_department(faculty_slug, department_slug):
    """Return (faculty, department) dicts matching the slugs, or (None, None)."""
    faculty = get_faculty(faculty_slug)
    if not faculty:
        return None, None
    for d in faculty["departments"]:
        if d["slug"] == department_slug:
            return faculty, d
    return faculty, None
