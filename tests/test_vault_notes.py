import unittest

from crossreview.vault_notes import parse_note, render_note, freshness
from crossreview.contracts import Blocked


class NoteTests(unittest.TestCase):
    now = "2026-12-20T12:00:00Z"
    later = "2026-12-21T12:00:00Z"
    create = dict(action="save", fields=dict(type="Procedure", title='Deploy "Atlas": staging',
                  description="Which workflow?", tags=["release"]), body="Use the Release workflow.\n",
                  evidence="Developer confirmed staging.")
    repeat = dict(action="save", fields=create["fields"])
    obsidian = (b'---\r\ntype: Procedure\r\ntitle: Atlas\r\ndescription: Staging\r\ntags:\r\n'
                b'  - release\r\ngenerated:\r\n  by: agent:crossreview\r\n'
                b'  at: 2026-12-19T12:00:00Z\r\nverified: 2026-12-19\r\nx-team: ops\r\n'
                b'---\r\nUse staging.\r\n\r\n## My notes\r\nKeep this.\r\n')
    correction = dict(action="save", fields={}, edit=dict(old="Use staging.", new="Use preview."))
    bad_date = b"---\ntype: Procedure\nstale_after: nonsense\n---\n"

    def test_round_trip(self):
        raw = render_note(None, self.create, self.now)
        note = parse_note(raw)
        self.assertEqual(note.fields["type"], "Procedure")
        self.assertEqual(note.fields["generated"]["by"], "agent:crossreview")
        self.assertEqual(render_note(note, self.repeat, self.later), raw)

    def test_preserve(self):
        changed = render_note(parse_note(self.obsidian), self.correction, self.now)
        for original in (b"x-team: ops", b"## My notes", b"verified:"):
            self.assertIn(original, changed)
        self.assertEqual(freshness(parse_note(self.bad_date), self.now), "revalidate")
        self.assertNotIn(b"\n", changed.replace(b"\r\n", b""))
        self.assertEqual(parse_note(changed).fields["generated"]["at"], self.now)

    def test_invalid(self):
        for raw in (b"---\ntype: A\ntype: B\n---\n", b"---\ntitle: A\n---\n",
                    b"---\ntype: A\nx: &anchor X\n---\n", b"---\ntype: A\nx: |\n  X\n---\n"):
            with self.subTest(raw=raw), self.assertRaises(Blocked):
                parse_note(raw)

    def test_yaml(self):
        import yaml
        raw = render_note(None, self.create, self.now)
        self.assertEqual(yaml.safe_load(raw.decode().split("---\n")[1]), parse_note(raw).fields)

    def test_retirement_reactivation_and_draft(self):
        raw = render_note(None, self.create, self.now)
        retired = parse_note(render_note(parse_note(raw), dict(action="retire"), self.later))
        self.assertEqual(freshness(retired, self.later), "deprecated")
        with self.assertRaises(Blocked):
            render_note(retired, self.repeat, self.later)
        revived = parse_note(render_note(retired, dict(self.repeat, evidence="New evidence"), self.later))
        self.assertEqual(freshness(revived, self.later), "current")
        self.assertIn("New evidence", revived.body)
        self.assertNotIn("New evidence", retired.body)
        draft = parse_note(render_note(revived, dict(action="save", fields={"status": "draft"}), self.later))
        self.assertEqual(freshness(draft, self.later), "draft")
        updated = parse_note(render_note(draft, dict(action="save", fields={"title": "Another"}), self.later))
        self.assertEqual(freshness(updated, self.later), "draft")

    def test_freshness_and_verification(self):
        for date, expected in (("2026-12-20", "revalidate"),
                               ("2026-12-20T13:00:00+01:00", "revalidate"),
                               ("2026-12-21", "current")):
            note = parse_note(f"---\ntype: Thing\nstale_after: {date}\n---\n".encode())
            self.assertEqual(freshness(note, self.now), expected)
        future = self.obsidian.replace(b"verified: 2026-12-19", b"verified: 2026-12-21")
        with self.assertRaises(Blocked):
            render_note(parse_note(future), self.correction, self.now)

    def test_unique_edits_and_unicode(self):
        note = parse_note(self.obsidian)
        for old in ("missing", "e"):
            with self.assertRaises(Blocked):
                render_note(note, dict(action="save", fields={}, edit={"old": old, "new": "!"}), self.now)
        create = dict(self.create, fields=dict(self.create["fields"], title="Rocket 🚀: \"test\""),
                      body="Example\n---\n")
        raw = render_note(None, create, self.now)
        self.assertEqual(parse_note(raw).fields["title"], create["fields"]["title"])
        import yaml
        self.assertEqual(yaml.safe_load(raw.decode().split("---\n")[1]), parse_note(raw).fields)

    def test_ambiguous_yaml_and_overlapping_edit(self):
        for frontmatter in (
            "tags:\n  - one\n    - two\n",
            "generated:\n  by: agent:crossreview\n    at: 2026-12-19T12:00:00Z\n",
            "x: 0x10\n", "x: 1e3\n", "x: True\n",
        ):
            with self.subTest(frontmatter=frontmatter), self.assertRaises(Blocked):
                parse_note(("---\ntype: Thing\n" + frontmatter + "---\n").encode())
        note = parse_note(b"---\ntype: Thing\n---\nbanana")
        with self.assertRaises(Blocked):
            render_note(note, dict(action="save", fields={}, edit={"old": "ana", "new": "other"}), self.now)
