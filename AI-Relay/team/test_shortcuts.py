"""Test the local Antigravity research shortcuts without a provider call."""
from pathlib import Path
import unittest

if __package__:
    from . import shortcuts, levels
else:
    import shortcuts, levels


class Shortcuts(unittest.TestCase):
    def test_shortcuts_are_standalone_and_preserve_verification(self):
        original = Path(__file__).with_name("SKILL.md").read_bytes()
        skills = shortcuts.render(original)
        self.assertEqual(set(skills), {"r1","r2","r3","r4","r5","roff","claude-team"})
        self.assertIn("No tools",skills["roff"].decode())
        self.assertEqual(skills["claude-team"], original)
        protocol = original.decode("utf-8").replace("\r\n","\n")
        self.assertIn(f"Default to `level={levels.DEFAULT_LEVEL}`",protocol)
        for level in (1,2,3,4,5):
            name = f"r{level}"
            body = skills[name].decode("utf-8")
            plan = levels.team_plan(level)
            self.assertIn(f"name: {name}\n",body)
            self.assertIn(f"explicitly invokes /{name}",body)
            self.assertIn("subsequent plain prompts",body)
            self.assertIn("/roff ends",body)
            self.assertIn(f"[L{level} · {('Low','Medium','High','XHigh','Max')[level-1]}]",body)
            self.assertIn("Omit it from exact formats",body)
            self.assertNotIn("for this turn, use integer",body)
            self.assertIn(f"`level={level}`",body)
            self.assertIn(f"`claude_effort={plan['claude_effort']}`",body)
            self.assertNotIn("Default to `level=",body)
            self.assertEqual(body.split("Default Opus mix")[1],protocol.split("Default Opus mix")[1])
            self.assertIn("Never rotate profiles",body)
            self.assertIn("L4 and L5 also test a falsifying case",body)

    def test_unrecognized_protocol_rejected(self):
        with self.assertRaises(ValueError):
            shortcuts.render(b"no protocol")
