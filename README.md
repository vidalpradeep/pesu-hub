# PESU Hub

*Made by Vidal Pradeep*

A local dashboard for **PESU Academy** that runs on your own PC. It collects every announcement in one place, sends Windows notifications for new ones, downloads all your course files into neat folders, and includes an attendance and bunk planner, an SGPA/CGPA calculator, and an optional Gmail link that tracks Google Forms you still need to fill.

It opens in your browser at **http://127.0.0.1:5057** and never runs on anyone else's server.

> Unofficial student project. It is not affiliated with or endorsed by PES University.

---

## Features

### 🏠 Home
- Exam countdown, new announcements, pending Google Forms with time left before each deadline, and alerts when you've been marked absent.

### 📰 News (announcements)
- Every PESU Academy announcement, searchable, with stars and one-click download of attached PDFs.
- Filters: Exams & timetables, Clubs & events, Rules & circulars, Placements.
- Hide what you don't need: backlog notices, other programmes, clubs, or your own mute keywords. Your own main exam notices (ESA/ISA timetables, results, seating, hall tickets) can't be hidden by accident.
- Watch keywords (hackathon, internship, placement, ...) mark matching announcements with ⭐.

### 🔔 Notifications
- Checks for new announcements every 30 minutes (configurable) and shows a native Windows toast, using built-in PowerShell, with no extra packages.
- Notifications are **off** until you turn them on in Settings.
- Optional **Start with Windows** runs it quietly in the background.

### 📚 Course files
- Pick a semester, tick subjects, press **Download everything**. Slides, notes and question banks are saved as:
  ```
  Documents\PESU Academy\Sem-3\UE25CS242A - Operating System\Unit 1 ...\Slides\01 - Introduction....pdf
  ```
- Running it again downloads **only new files**.

### 📅 Attendance & bunk planner
- Attendance per subject. Under 75%? It tells you, *"ur done buddy 💀"*, and how many classes in a row you need to attend.
- Pick a target % and it tells you how many more classes you can bunk before the semester ends.
- Remaining classes are worked out from **your PESU timetable laid over the official PESU calendar**: holidays, ISA days, swap days like "Tuesday timetable", and the last working day.
- Click any calendar day to plan a bunk (whole day or specific classes), mark a surprise holiday, or say classes will happen. **Today is a holiday** marks today in one click.
- **Bridge bunks:** finds long weekends you can get from a single 1–2 day bunk.
- **Study-week planner** and **what-if skip** ("what happens to my attendance if I skip these dates?").

### 🎓 Grades: SGPA / CGPA
- Uses PESU's real scheme (checked against actual results):
  - ISA 1 and ISA 2 are each /40 → scaled to /20 → 40, + assignment /10 → **final ISA /50**
  - ESA /100 → scaled to /50 → total /100
  - 5-credit courses add lab /20 → total /120, scaled back to /100
  - SGPA = Σ(credits × grade points) / credits; CGPA = credit-weighted average of SGPAs
- **What-ifs:** the ESA mark you need for each grade, and the SGPA you need next semester to reach a target CGPA.

### 📝 Forms (optional Gmail link)
- Connects to Gmail over IMAP with a **Gmail app password** (read-only) and finds Google Form links from PESU mail for *your* subjects.
- Detects submission receipts ("Thanks for filling out …") to mark forms as done, parses deadlines, and resolves `forms.gle` short links.
- You can mark forms done by hand when the form owner didn't enable receipts.

### 🔎 Search
- One search box covers announcements and every course file title.

### 🔐 Stays signed in
- Pings PESU every few minutes so the 20-minute logout doesn't hit you. With *Remember me*, it signs you back in automatically when PESU logs you out.

---

## Privacy and safety

- **Read-only by design.** The PESU client only calls the pages a student uses to *view* things (announcements, semesters, subjects, units, classes, materials) and file-download links. It never submits feedback, withdraws or drops subjects, or changes anything on your account.
- Your password only goes to `pesuacademy.com`. With *Remember me* ticked, it's stored in **Windows Credential Manager** (via `keyring`), never in a file. The Gmail app password is stored the same way.
- **Settings → Sign out & forget my password** removes stored passwords *and* your personal data from the PC.
- App data lives in `%USERPROFILE%\.pesu-hub\` (SQLite). Downloads go to `Documents\PESU Academy` (changeable in Settings).
- The server binds to `127.0.0.1` only, so nothing on your network can reach it.

---

## Getting started

### Option 1: Ready-made exe (easiest)
1. Download **`PESU Hub.exe`** from the [Releases](../../releases) page.
2. If Windows shows *"Windows protected your PC"*, click **More info → Run anyway** (the app isn't from the Microsoft Store).
3. A console window opens, then the app opens in your browser. Keep the console open while you use it.
4. Sign in with your own PESU Academy SRN and password.

### Option 2: Run from source
Requires **Python 3.10+** on Windows.

```powershell
git clone https://github.com/vidalpradeep/pesu-hub.git
cd pesu-hub
```

Then double-click **`Start PESU Hub.bat`**. On first run it creates a virtual environment in `%LOCALAPPDATA%\PESU-Hub\venv` (outside OneDrive, so syncing can't break it) and installs the dependencies.

Or manually:
```powershell
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m pesuhub
```

### Build the exe yourself
```powershell
pip install pyinstaller
pyinstaller --onefile --name "PESU Hub" --add-data "pesuhub/static;pesuhub/static" --version-file version_info.txt run_pesu_hub.py
```

---

## Project structure

```
pesu-hub/
├── pesuhub/
│   ├── app.py        # Flask app: REST API, background checker, keep-alive, startup
│   ├── pesu.py       # Read-only PESU Academy client (login, CSRF, scraping, downloads)
│   ├── planner.py    # Attendance maths, bunk planner, bridges, what-if
│   ├── gpa.py        # SGPA / CGPA / ESA-needed calculations
│   ├── mail.py       # Optional Gmail IMAP scan for Google Forms + receipts
│   ├── filters.py    # Announcement categories and mute rules
│   ├── notify.py     # Windows toast notifications via PowerShell
│   ├── store.py      # SQLite store: announcements, materials, settings, cache
│   └── static/       # Single-page UI (index.html) and memes
├── run_pesu_hub.py   # Entry point for the PyInstaller build
├── version_info.txt  # Windows exe version metadata
├── Start PESU Hub.bat
└── requirements.txt
```

## Tech stack
- **Backend:** Python, Flask, Requests, BeautifulSoup4, SQLite, keyring, imaplib
- **Frontend:** a single vanilla HTML/CSS/JS page, no build step
- **Packaging:** PyInstaller (single-file Windows exe)

## API overview
| Endpoint | What it does |
| --- | --- |
| `POST /api/login`, `/api/logout` | Sign in / sign out (and forget data) |
| `GET /api/announcements`, `POST /api/announcements/refresh` | List / refresh announcements |
| `GET /api/semesters`, `/api/subjects`, `/api/materials` | Browse course structure |
| `POST /api/scan`, `/api/download`, `GET /api/job` | Index and bulk-download course files, with progress |
| `GET /api/attendance/plan`, `POST /api/attendance/day(s)` | Bunk planner and calendar overrides |
| `GET /api/grades`, `POST /api/grades/whatif` | SGPA/CGPA and what-ifs |
| `GET /api/gmail`, `POST /api/gmail/connect` … | Google Forms tracking |
| `POST /api/settings`, `/api/startup` | Settings and Start with Windows |

## License
[MIT](LICENSE)
