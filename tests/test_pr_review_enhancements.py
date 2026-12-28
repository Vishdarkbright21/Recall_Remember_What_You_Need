import unittest

import learning_engine


class TestPrReviewEnhancements(unittest.TestCase):
    def test_page_coverage_detects_missing_pages(self):
        md = "## Page 1\nIntro\n\n## Page 2\nBody\n\n## Page 4\nEnd"
        cov = learning_engine.check_page_coverage(md, expected_pages=5)
        self.assertTrue(cov["has_gaps"])
        self.assertEqual(cov["extracted_pages"], [1, 2, 4])
        self.assertEqual(cov["missing_pages"], [3, 5])
        self.assertIn("Page 3", cov["message"])
        self.assertIn("Page 5", cov["message"])

    def test_page_coverage_complete_has_no_gaps(self):
        md = "## Page 1\nA\n\n## Page 2\nB"
        cov = learning_engine.check_page_coverage(md, expected_pages=2)
        self.assertFalse(cov["has_gaps"])
        self.assertEqual(cov["missing_pages"], [])
        self.assertEqual(cov["message"], "")

    def test_formula_confidence_flags_ambiguous_math(self):
        md = "\n".join([
            "## Page 2",
            "Force is **F = m * a**.",
            "Energy: $E = m c^2$",
            "Unclear line: x = [illegible] + 2",
            "Broken brace: $\\frac{a{b}$",
            "Bad confusable: $y = 2O + 1$",
            "Incomplete: $z = a +$",
            "Unbalanced dollar: $k = 5",
        ])
        flags = learning_engine.check_formula_confidence(md)
        reasons = " | ".join(f["reason"] for f in flags)
        self.assertIn("[illegible]", reasons)
        self.assertIn("curly braces", reasons)
        self.assertIn("confusable", reasons)
        self.assertIn("incomplete", reasons)
        self.assertIn("'$'", reasons)
        self.assertTrue(all(f["page_ref"] == "Page 2" for f in flags))

    def test_append_key_points_section_extracts_and_is_idempotent(self):
        md = "\n".join([
            "# Newton's Laws",
            "**Inertia**: An object stays at rest unless acted on by a net force.",
            "For constant mass, **F = m * a**.",
            "Inline math: $p = m v$.",
            "Definition: Momentum is the product of mass and velocity.",
        ])
        once = learning_engine.append_key_points_section(md)
        self.assertIn("## Key Points & Formulas", once)
        self.assertIn("### Formulas", once)
        self.assertIn("F = m * a", once)
        self.assertIn("$p = m v$", once)
        self.assertIn("### Definitions & Takeaways", once)
        self.assertIn("Inertia", once)
        self.assertIn("Momentum", once)

        twice = learning_engine.append_key_points_section(once)
        self.assertEqual(once, twice)


if __name__ == "__main__":
    unittest.main()
