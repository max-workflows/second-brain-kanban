"""Talks to the server the way an agent does: an MCP client over stdio. Skipped without the MCP library."""
import asyncio
import importlib.util
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


@unittest.skipUnless(importlib.util.find_spec("mcp"), "pip install -r board_mcp/requirements.txt")
class ServerTest(unittest.TestCase):
    def test_a_client_takes_a_card_to_review(self):
        from mcp import Client, StdioServerParameters

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        vault = pathlib.Path(folder.name) / "vault"
        shutil.copytree(ROOT / "sample-vault", vault)
        server = StdioServerParameters(command=sys.executable, args=["-m", "board_mcp.server"], cwd=str(ROOT),
                                       env={**os.environ, "VAULT_PATH": str(vault)})
        card = "T003-design-the-card-layout"

        async def session():
            async with Client(server) as client:
                tools = sorted(t.name for t in (await client.list_tools()).tools)
                refused = await client.call_tool("finish_card", {"card_id": card, "result": "too early"})
                started = await client.call_tool("start_card", {"card_id": card})
                finished = await client.call_tool("finish_card", {"card_id": card, "result": "Two variants."})
                read = await client.call_tool("read_card", {"card_id": card})
                return tools, refused, started, finished, read

        tools, refused, started, finished, read = asyncio.run(session())
        self.assertEqual(tools, ["add_card", "ask_owner", "finish_card", "list_cards", "read_card", "start_card"])
        self.assertTrue(refused.is_error)
        self.assertIn("It has to be in 'In progress'", refused.content[0].text)
        self.assertFalse(started.is_error or finished.is_error)
        self.assertEqual(read.structured_content["column"], "Review")
        self.assertIn("## Result\n\nTwo variants.", read.structured_content["task"])


if __name__ == "__main__":
    unittest.main()
