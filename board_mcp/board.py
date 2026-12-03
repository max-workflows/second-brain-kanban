"""The board operations an agent is allowed to use. Standard library only.

Works on the same files as the web app (docs/VAULT-FORMAT.md). A card is moved by moving its lines, so the rest of
Kanban.md stays as it was. The five columns are found by position, because their titles can be renamed.
There is no operation that puts a card into the last column: only the owner does that.
"""
import datetime
import os
import pathlib
import re
import tempfile

BACKLOG, NEXT, IN_PROGRESS, REVIEW = range(4)
MAX_TASK = 20_000
WAITING = "needs-answer"

CARD = re.compile(r"^- \[[ xX]\] ?(.*)$")
LINK = re.compile(r"\[\[Tasks/([^\]|/\\]+?)(?:\.md)?(?:\|([^\]]*))?\]\]")
TAG = re.compile(r"(?<!\S)#([\w/-]+)")


class BoardError(Exception):
    """A request that cannot be carried out. The message is meant for the agent."""


def is_safe_id(card_id):
    return bool(re.fullmatch(r"[^\W_][\w. -]{0,119}", card_id)) and ".." not in card_id


def clean_title(text):
    return " ".join(text.split()).replace("[", "(").replace("]", ")").replace("|", "/")[:200].strip()


def clean_tags(tags):
    cleaned = (re.sub(r"[^\w/-]+", "-", t.strip().lstrip("#").lower()).strip("-") for t in tags)
    return list(dict.fromkeys(t for t in cleaned if t and not t.isdigit()))[:10]


def slugify(text, limit=40):
    words = "".join(c if c.isalnum() else " " for c in text.lower()).split()
    return "-".join(words)[:limit].rstrip("-") or "card"


def parse_card(line):
    """A card that links to a task file, or None for any other line."""
    found = CARD.match(line)
    link = found and LINK.search(found[1])
    if not link or not is_safe_id(link[1]):
        return None
    tags = [t.lower() for t in TAG.findall(found[1].replace(link[0], "")) if not t.isdigit()]
    return {"id": link[1], "title": (link[2] or "").strip() or link[1], "tags": tags}


def find_columns(lines):
    """For each column the numbers of its heading line and of the line after its last one."""
    starts, end, fenced = [], len(lines), False
    for i, line in enumerate(lines):
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced and starts and (line == "***" or line.startswith("%% kanban:settings")):
            end = i
            break
        elif not fenced and line.startswith("## "):
            starts.append(i)
    if len(starts) != 5:
        raise BoardError(f"The board must have five columns, found {len(starts)}.")
    return list(zip(starts, [*starts[1:], end]))


def insert_card(lines, column, block):
    """Puts the lines of a card at the end of a column."""
    start, end = find_columns(lines)[column]
    at = end
    while at > start + 1 and not lines[at - 1].strip():
        at -= 1
    if at == start + 1:  # an empty column keeps one blank line under its heading
        if at < end and not lines[at].strip():
            at += 1
        else:
            block = ["", *block]
    lines[at:at] = block


def write_atomic(file, text):
    handle, name = tempfile.mkstemp(dir=file.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(text.encode("utf-8"))
        os.replace(name, file)
    finally:
        pathlib.Path(name).unlink(missing_ok=True)


class Board:
    def __init__(self, vault):
        self.kanban = pathlib.Path(vault).resolve() / "Kanban.md"
        self.tasks = self.kanban.parent / "Tasks"
        if not self.kanban.is_file():
            raise BoardError("No Kanban.md in the vault folder.")

    # Every operation reads the files again: Obsidian, the web app or a person may have changed them.

    def _read(self):
        text = self.kanban.read_bytes().decode("utf-8")
        newline = "\r\n" if "\r\n" in text else "\n"
        return text.replace("\r\n", "\n").split("\n"), newline

    def _find(self, card_id, allowed=None):
        """The card, where it is, and the file contents it was found in."""
        lines, newline = self._read()
        columns = find_columns(lines)
        names = [lines[start][3:].strip() for start, _ in columns]
        for number, (start, end) in enumerate(columns):
            for at in range(start + 1, end):
                card = parse_card(lines[at])
                if card and card["id"] == card_id:
                    if allowed and number not in allowed:
                        wanted = " or ".join(repr(names[n]) for n in allowed)
                        raise BoardError(f"The card is in {names[number]!r}. It has to be in {wanted}.")
                    return {**card, "column": names[number]}, at, lines, newline
        raise BoardError(f"No card with the id {card_id!r} on the board.")

    def _task_file(self, card_id):
        file = self.tasks / f"{card_id}.md"
        if not is_safe_id(card_id) or file.resolve().parent != self.tasks.resolve():
            raise BoardError("The task file would be outside the Tasks folder.")
        return file

    def list_cards(self):
        """Every column with its cards. Plain cards typed by hand, without a task file, are not listed."""
        lines, _ = self._read()
        return [{"column": lines[start][3:].strip(),
                 "cards": [c for c in map(parse_card, lines[start + 1:end]) if c]}
                for start, end in find_columns(lines)]

    def read_card(self, card_id):
        card = self._find(card_id)[0]
        file = self._task_file(card_id)
        return {**card, "task": file.read_text(encoding="utf-8") if file.is_file() else ""}

    def add_card(self, title, details="", tags=()):
        """A new card goes to the first column: the owner decides what is next."""
        title, details = clean_title(title), details.strip()
        if not title:
            raise BoardError("A card needs a title.")
        body = f"---\ncreated: {datetime.date.today():%Y-%m-%d}\n---\n\n# {title}\n"
        if details:
            body += f"\n{details}\n"
        if len(body) > MAX_TASK:
            raise BoardError(f"The details are too long: the task file is limited to {MAX_TASK} characters.")
        lines, newline = self._read()
        find_columns(lines)  # refuse a broken board before anything is written
        self.tasks.mkdir(exist_ok=True)
        taken = [f.stem for f in self.tasks.glob("*.md")] + [m[1] for line in lines for m in LINK.finditer(line)]
        number = max((int(m[1]) for m in map(re.compile(r"T(\d+)-").match, taken) if m), default=0) + 1
        card_id = f"T{number:03d}-{slugify(title)}"
        with open(self._task_file(card_id), "x", encoding="utf-8", newline="\n") as out:
            out.write(body)
        line = f"- [ ] [[Tasks/{card_id}|{title}]]" + "".join(f" #{t}" for t in clean_tags(tags))
        insert_card(lines, BACKLOG, [line])
        write_atomic(self.kanban, newline.join(lines))
        return card_id

    def _move(self, card_id, allowed, target, tag=None):
        card, at, lines, newline = self._find(card_id, allowed)
        end = at + 1
        while end < len(lines) and lines[end].strip() and lines[end][0] in " \t":
            end += 1
        block = lines[at:end]  # the card line and the indented lines under it
        del lines[at:end]
        if tag and tag not in card["tags"]:
            block[0] = f"{block[0].rstrip()} #{tag}"
        insert_card(lines, target, block)
        write_atomic(self.kanban, newline.join(lines))

    def _append(self, card_id, heading, text):
        text = text.strip()
        if not text:
            raise BoardError("The text is empty.")
        file = self._task_file(card_id)
        old = file.read_text(encoding="utf-8").rstrip() if file.is_file() else ""
        sections = [line for line in old.splitlines() if line.startswith("## ")]
        marker = f"## {heading}"
        new = "\n\n".join(p for p in (old, "" if sections[-1:] == [marker] else marker, text) if p) + "\n"
        if len(new) > MAX_TASK:
            raise BoardError(f"The task file is limited to {MAX_TASK} characters. Write a shorter text.")
        write_atomic(file, new)

    def start_card(self, card_id):
        if WAITING in self._find(card_id, [NEXT])[0]["tags"]:
            raise BoardError("The card waits for the owner's answer.")
        self._move(card_id, [NEXT], IN_PROGRESS)

    def finish_card(self, card_id, result):
        self._find(card_id, [IN_PROGRESS])  # refuse before anything is written
        self._append(card_id, "Result", result)
        self._move(card_id, [IN_PROGRESS], REVIEW)

    def ask_owner(self, card_id, question):
        self._find(card_id, [NEXT, IN_PROGRESS])
        self._append(card_id, "Question", question)
        self._move(card_id, [NEXT, IN_PROGRESS], NEXT, tag=WAITING)
