"""Initial courses and staff, from the department website (csc.jfn.ac.lk), December 2026.

Loaded once into an empty database; after that, admins edit them in the app (Setup page).
For each level the newest syllabus block on the website is used:

- S: https://csc.jfn.ac.lk/courses-direct-intake/
     1S from 2016/2017, 2S from 2017/2018, 3S from 2018/2019, 4S from 2019/2020
- G, M: https://csc.jfn.ac.lk/courses-physical-science/
     1G and 2G from 2016/2017, 3G and 3M from 2018/2019, 4M from 2019/2020
- X: https://csc.jfn.ac.lk/courses-level-4x/   from 2019/2020
- Staff: https://csc.jfn.ac.lk/staff/ up to and including Visiting Lecturers
"""

STREAMS = {
    "S": "Direct intake",
    "G": "Physical Science",
    "M": "Physical Science",
    "X": "Level 4X",
}

# (code, title, credits). Level and stream come from the code: CSC<level>..<stream><credits>.
COURSES = [
    # Level 1S
    ("CSC101S3", "Foundations of Computer Science", 3),
    ("CSC102S3", "Computer Programming I", 3),
    ("CSC103S3", "Introduction to Computer Systems", 3),
    ("CSC104S2", "Mathematics for Computing I", 2),
    ("CSC105S3", "Statistics for Computing I", 3),
    ("CSC106S3", "Human Computer Interaction", 3),
    ("CSC107S2", "Multimedia Technologies", 2),
    ("CSC108S2", "Design of Algorithms", 2),
    ("CSC109S2", "Introduction to Computer Security and Cryptography", 2),
    ("CSC110S2", "Organisational Behaviour", 2),
    ("CSC111S2", "Mathematics for Computing II", 2),
    ("CSC112S3", "Statistics for Computing II", 3),
    # Level 2S
    ("CSC201S2", "Database Systems Concepts and Design", 2),
    ("CSC202S2", "Computer Programming II", 2),
    ("CSC203S2", "Operating Systems", 2),
    ("CSC204S2", "Data Structures & Algorithms", 2),
    ("CSC205S2", "Software Engineering", 2),
    ("CSC206S4", "Mathematics for Computing III", 4),
    ("CSC207S3", "Computer Architecture", 3),
    ("CSC208S3", "Concepts of Programming Languages", 3),
    ("CSC209S3", "Bioinformatics", 3),
    ("CSC210S3", "Web Technologies", 3),
    ("CSC211S2", "Emerging Trends in Computer Science", 2),
    ("CSC212S2", "Professional Practice", 2),
    # Level 3S
    ("CSC301S3", "Rapid Application Development", 3),
    ("CSC302S2", "Computer Programming III", 2),
    ("CSC303S2", "Data Communication and Computer Networks", 2),
    ("CSC304S3", "Team Software Project", 3),
    ("CSC305S2", "Graphics and Visual Computing", 2),
    ("CSC306S3", "Advanced Database Design and Systems", 3),
    ("CSC307S3", "Advanced Topics in Computer Networks", 3),
    ("CSC308S3", "Artificial Intelligence", 3),
    ("CSC309S3", "High Performance Computing", 3),
    ("CSC310S3", "Image Processing and Computer Vision", 3),
    ("CSC311S3", "Machine Learning", 3),
    ("CSC312S3", "Mobile Computing", 3),
    # Level 4S
    ("CSC401S3", "Advanced Algorithms", 3),
    ("CSC402S3", "Compiler Design", 3),
    ("CSC403S3", "Data Science", 3),
    ("CSC404S3", "Information Systems Security", 3),
    ("CSC405S3", "Systems and Network Administration", 3),
    ("CSC406S6", "Research Project", 6),
    ("CSC407S6", "Industrial Training", 6),
    # Level 1G
    ("CSC101G3", "Foundations of Computer Science", 3),
    ("CSC102G3", "Computer Programming I", 3),
    ("CSC103G2", "Multimedia Technologies", 2),
    ("CSC104G2", "Design of Algorithms", 2),
    # Level 2G
    ("CSC201G2", "Database Systems Concepts and Design", 2),
    ("CSC202G2", "Computer Programming II", 2),
    ("CSC203G2", "Operating Systems", 2),
    ("CSC204G2", "Data Structures & Algorithms", 2),
    ("CSC205G2", "Software Engineering", 2),
    # Level 3G
    ("CSC301G3", "Rapid Application Development", 3),
    ("CSC302G2", "Computer Programming III", 2),
    ("CSC303G2", "Data Communication and Computer Networks", 2),
    ("CSC304G3", "Team Software Project", 3),
    ("CSC305G2", "Graphics and Visual Computing", 2),
    # Level 3M
    ("CSC301M3", "Advanced Database Design and Systems", 3),
    ("CSC302M3", "Advanced Topics in Computer Networks", 3),
    ("CSC303M3", "Artificial Intelligence", 3),
    ("CSC304M3", "High Performance Computing", 3),
    ("CSC305M3", "Image Processing and Computer Vision", 3),
    ("CSC306M3", "Machine Learning", 3),
    ("CSC307M3", "Mobile Computing", 3),
    # Level 4M
    ("CSC401M3", "Advanced Algorithms", 3),
    ("CSC402M3", "Compiler Design", 3),
    ("CSC403M3", "Data Science", 3),
    ("CSC404M3", "Information Systems Security", 3),
    ("CSC405M3", "Systems and Network Administration", 3),
    ("CSC406M6", "Research Project", 6),
    ("CSC407M6", "Industrial Training", 6),
    # Level 4X
    ("CSC401X2", "Advanced Java Programming", 2),
    ("CSC402X2", "Computer Networking Certification", 2),
    ("CSC403X2", "Computer System Administration", 2),
    ("CSC404X2", "Mobile Platforms and Development Environments", 2),
    ("CSC405X6", "Team Project", 6),
    ("CSC406X8", "Industrial Training", 8),
]

STAFF_CATEGORIES = ["Professor", "Senior Lecturer", "Lecturer", "Visiting Lecturer", "Other"]

# Initials used in the timetable. Only those that are certain; admins add the rest on the Staff tab.
STAFF_CODES = {
    "A. Ramanan": "AR",
    "E. Y. A. Charles": "EYAC",
    "K. Thabotharan": "KT",
    "B. Mayurathan": "BM",
    "S. Suthakar": "SSu",
    "K. Sarveswaran": "KS",
    "S. Shriparen": "SSh",
    "T. Kokul": "TK",
    "J. Samantha Tharani": "STJ",
}

# (title, name, designation, category, email)
STAFF = [
    ("Prof.", "M. Siyamalan", "Professor in Computer Science; Head of the Department", "Professor", "siyam@univ.jfn.ac.lk"),
    ("Prof.", "A. Ramanan", "Professor in Computer Science", "Professor", "a.ramanan@univ.jfn.ac.lk"),
    ("Dr.", "E. Y. A. Charles", "Senior Lecturer Gr. I", "Senior Lecturer", "charles.ey@univ.jfn.ac.lk"),
    ("Dr.", "K. Thabotharan", "Senior Lecturer Gr. I", "Senior Lecturer", "thabo@univ.jfn.ac.lk"),
    ("Dr. (Mrs.)", "B. Mayurathan", "Senior Lecturer Gr. I", "Senior Lecturer", "barathym@univ.jfn.ac.lk"),
    ("Mr.", "S. Suthakar", "Senior Lecturer Gr. I", "Senior Lecturer", "sosuthakar@univ.jfn.ac.lk"),
    ("Dr.", "K. Sarveswaran", "Senior Lecturer Gr. I", "Senior Lecturer", "sarves@univ.jfn.ac.lk"),
    ("Dr.", "S. Shriparen", "Senior Lecturer Gr. II", "Senior Lecturer", "shriparens@univ.jfn.ac.lk"),
    ("Dr.", "T. Kokul", "Senior Lecturer Gr. II", "Senior Lecturer", "kokul@univ.jfn.ac.lk"),
    ("Dr. (Ms.)", "J. Samantha Tharani", "Senior Lecturer Gr. II", "Senior Lecturer", "samantha@univ.jfn.ac.lk"),
    ("Dr. (Ms.)", "R. Nirthika", "Lecturer", "Lecturer", "nirthika@univ.jfn.ac.lk"),
    ("Ms.", "M. Mayuravaani", "Lecturer (Probationary), on study leave", "Lecturer", "mayu@univ.jfn.ac.lk"),
    ("Mrs.", "N. Kesavi", "Lecturer (Probationary)", "Lecturer", "kesavikanesh@gmail.com"),
    ("Dr.", "S. Mahesan", "Senior Lecturer Gr. I", "Visiting Lecturer", "mahesans@univ.jfn.ac.lk"),
    ("Dr.", "Y. Rahulamathavan", "Senior Lecturer in Cyber Security and Data Analytics, Loughborough University London", "Visiting Lecturer", "Y.Rahulamathavan@lboro.ac.uk"),
    ("Mr.", "N. Sayooran", "Director, WebTegy Inc., Toronto", "Visiting Lecturer", "sayooran@webtegy.com"),
]


def parse_code(code: str):
    """(level, stream, credits) from a code like CSC101S3, or None if it doesn't follow the pattern."""
    import re

    m = re.fullmatch(r"[A-Z]{3}(\d)\d{2}([SGMX])(\d+)", code.strip().upper())
    if not m:
        return None
    return int(m.group(1)), m.group(2), int(m.group(3))
