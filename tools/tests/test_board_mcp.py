import pathlib
import shutil
import tempfile
import unittest

from board_mcp.board import Board, BoardError

SAMPLE = pathlib.Path(__file__).resolve().parents[2] / "sample-vault"
FIRST, WAITING_COLUMN, WORKING, REVIEW, LAST = range(5)


class BoardTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.vault = pathlib.Path(folder.name) / "vault"
        shutil.copytree(SAMPLE, self.vault)
        self.kanban = self.vault / "Kanban.md"
        self.kanban.write_bytes(self.kanban.read_bytes().replace(b"\r\n", b"\n"))
        self.original = self.kanban.read_bytes()
        self.board = Board(self.vault)

    def ids(self, column):
        return [card["id"] for card in self.board.list_cards()[column]["cards"]]

    def task(self, card_id):
        return (self.vault / "Tasks" / f"{card_id}.md").read_text(encoding="utf-8")

    def change_board(self, old, new):
        text = self.kanban.read_text(encoding="utf-8")
        self.assertIn(old, text)
        self.kanban.write_bytes(text.replace(old, new).encode("utf-8"))

    def test_lists_columns_and_cards(self):
        columns = self.board.list_cards()
        self.assertEqual([c["column"] for c in columns], ["Backlog", "Next", "In progress", "Review", "Done"])
        self.assertEqual(columns[0]["cards"][0],
                         {"id": "T001-plan-the-weekly-review", "title": "Plan the weekly review", "tags": ["planning"]})

    def test_reads_a_card_with_its_task_file(self):
        card = self.board.read_card("T003-design-the-card-layout")
        self.assertEqual(card["column"], "Next")
        self.assertIn("# Design the card layout", card["task"])

    def test_adds_a_card_to_the_first_column(self):
        card_id = self.board.add_card("Check [the] links | twice", "Every page.", ["#Docs", "2026", "two words"])
        self.assertEqual(card_id, "T009-check-the-links-twice")
        self.assertEqual(self.ids(FIRST)[-1], card_id)
        added = f"\n- [ ] [[Tasks/{card_id}|Check (the) links / twice]] #docs #two-words".encode()
        self.assertEqual(self.kanban.read_bytes().replace(added, b""), self.original)
        self.assertRegex(self.task(card_id), r"^---\ncreated: \d{4}-\d\d-\d\d\n---\n\n# Check \(the\) links / twice\n\nEvery page\.\n$")

    def test_starting_and_finishing_moves_only_that_card(self):
        card_id = "T003-design-the-card-layout"
        line = f"- [ ] [[Tasks/{card_id}|Design the card layout]] #design\n".encode()
        self.board.start_card(card_id)
        self.assertEqual(self.ids(WORKING)[-1], card_id)
        self.board.finish_card(card_id, "Drew two variants.")
        self.assertEqual(self.ids(REVIEW)[-1], card_id)
        self.assertEqual(self.kanban.read_bytes().replace(line, b""), self.original.replace(line, b""))
        self.assertTrue(self.task(card_id).endswith("\n\n## Result\n\nDrew two variants.\n"))

    def test_an_emptied_column_can_be_filled_again(self):
        card_id = "T005-build-drag-and-drop"
        self.board.finish_card(card_id, "Done.")
        self.board.start_card("T003-design-the-card-layout")
        self.assertIn("## In progress\n\n- [ ] [[Tasks/T003-design-the-card-layout|Design the card layout]] #design\n\n\n## Review",
                      self.kanban.read_text(encoding="utf-8"))

    def test_keeps_sub_lines_notes_and_windows_newlines(self):
        self.change_board("#design\n- [ ] [[Tasks/T004", "#design\n    - a note under the card\n- [ ] [[Tasks/T004")
        self.kanban.write_bytes(self.kanban.read_bytes().replace(b"\n", b"\r\n"))
        self.board.start_card("T003-design-the-card-layout")
        text = self.kanban.read_bytes()
        self.assertIn(b"Design the card layout]] #design\r\n    - a note under the card\r\n\r\n", text)
        self.assertEqual(text.count(b"\n"), text.count(b"\r\n"))
        self.assertIn(b"**Complete**", text)
        self.assertIn(b"%% kanban:settings", text)

    def test_works_when_columns_are_renamed(self):
        self.change_board("## Next\n", "## Up next\n")
        self.board.start_card("T003-design-the-card-layout")
        self.assertIn("T003-design-the-card-layout", self.ids(WORKING))

    def test_a_question_goes_back_with_a_tag_and_the_card_cannot_be_started(self):
        card_id = "T003-design-the-card-layout"
        self.board.start_card(card_id)
        self.board.ask_owner(card_id, "Which size?")
        self.assertEqual(self.board.read_card(card_id)["tags"], ["design", "needs-answer"])
        self.assertEqual(self.board.read_card(card_id)["column"], "Next")
        self.assertIn("## Question\n\nWhich size?", self.task(card_id))
        with self.assertRaisesRegex(BoardError, "answer"):
            self.board.start_card(card_id)

    def test_text_goes_under_the_heading_it_belongs_to(self):
        card_id = "T003-design-the-card-layout"
        self.board.ask_owner(card_id, "First?")
        self.board.ask_owner(card_id, "Second?")
        self.assertEqual(self.task(card_id).count("## Question"), 1)
        self.assertTrue(self.task(card_id).endswith("First?\n\nSecond?\n"))

    def test_refuses_the_wrong_column_without_writing(self):
        before = self.task("T001-plan-the-weekly-review")
        for action in (lambda: self.board.start_card("T001-plan-the-weekly-review"),
                       lambda: self.board.finish_card("T001-plan-the-weekly-review", "x"),
                       lambda: self.board.ask_owner("T007-create-the-project-plan", "x"),
                       lambda: self.board.finish_card("T005-build-drag-and-drop", "   ")):
            with self.assertRaises(BoardError):
                action()
        self.assertEqual(self.kanban.read_bytes(), self.original)
        self.assertEqual(self.task("T001-plan-the-weekly-review"), before)

    def test_nothing_reaches_the_last_column(self):
        finished = self.ids(LAST)
        for column in self.board.list_cards():
            for card in column["cards"]:
                for action, args in ((self.board.start_card, ()), (self.board.finish_card, ("r",)),
                                     (self.board.ask_owner, ("q",))):
                    try:
                        action(card["id"], *args)
                    except BoardError:
                        pass
        self.board.add_card("One more")
        self.assertEqual(self.ids(LAST), finished)

    def test_refuses_ids_that_leave_the_tasks_folder(self):
        self.change_board("[[Tasks/T001-plan-the-weekly-review|", "[[Tasks/..|")
        for bad in ("..", "../Kanban", "T001/../../x", "C:\\x"):
            with self.assertRaises(BoardError):
                self.board.read_card(bad)

    def test_too_long_text_changes_nothing(self):
        with self.assertRaisesRegex(BoardError, "limited"):
            self.board.finish_card("T005-build-drag-and-drop", "x" * 20_000)
        with self.assertRaisesRegex(BoardError, "limited"):
            self.board.add_card("Long", "x" * 20_000)
        self.assertEqual(self.kanban.read_bytes(), self.original)
        self.assertEqual(len(list((self.vault / "Tasks").glob("*.md"))), 8)

    def test_refuses_a_board_without_five_columns(self):
        self.change_board("## Review\n", "Review\n")
        with self.assertRaisesRegex(BoardError, "five columns"):
            self.board.add_card("x")
        self.assertEqual(len(list((self.vault / "Tasks").glob("*.md"))), 8)

    def test_leaves_no_temporary_files(self):
        self.board.finish_card("T005-build-drag-and-drop", "Done.")
        self.assertEqual(list(self.vault.rglob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
