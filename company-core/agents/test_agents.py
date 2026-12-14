import unittest
from pathlib import Path

from sheets_board import load_roster, notify_slack, valid_agent_tags, validate_review_inputs


class AgentRosterTests(unittest.TestCase):
    def test_roster_structure_and_phase_lock(self):
        roster = load_roster(Path(__file__).resolve().parent / "roster.json")
        self.assertEqual(roster["phase_lock"], "phase-1-rich-english")
        self.assertTrue(roster["ops_board_spreadsheet_id"])

        agents = roster["agents"]
        self.assertEqual(len(agents), 9)
        reviewers = [a for a in agents if a["role_type"] == "reviewer"]
        specialists = [a for a in agents if a["role_type"] == "specialist"]
        self.assertEqual(len(reviewers), 1)
        self.assertEqual(reviewers[0]["tag"], "@mgr-reviewer")
        self.assertEqual(len(specialists), 8)

        for sp in specialists:
            self.assertEqual(sp["line_manager"], "@mgr-reviewer")
            self.assertTrue(sp["single_task_charter"])
            self.assertTrue(sp["owned_paths"])
            self.assertIn("spend_money", sp["forbidden_actions"])

    def test_valid_agent_tags(self):
        roster = load_roster()
        tags = valid_agent_tags(roster)
        self.assertIn("@agent-uk-feed", tags)
        self.assertIn("@mgr-reviewer", tags)
        self.assertIn("@nwachuya", tags)

    def test_review_validation(self):
        validate_review_inputs("APPROVED", 5)
        validate_review_inputs("REJECTED", 2)
        with self.assertRaises(ValueError):
            validate_review_inputs("MAYBE", 3)
        with self.assertRaises(ValueError):
            validate_review_inputs("APPROVED", 6)
        with self.assertRaises(ValueError):
            validate_review_inputs("REJECTED", 0)

    def test_slack_noops_without_token(self):
        self.assertFalse(notify_slack("SLACK_CH_OPS", "test ping"))


if __name__ == "__main__":
    unittest.main()
