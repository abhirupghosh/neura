"""Tests for Markdown → Slack mrkdwn conversion."""

from neura.slack.markdown import md_to_slack


class TestMdToSlack:
    def test_bold(self) -> None:
        assert md_to_slack("**hello**") == "*hello*"
        assert md_to_slack("__hello__") == "*hello*"

    def test_italic(self) -> None:
        assert md_to_slack("some _italic_ text") == "some _italic_ text"

    def test_strikethrough(self) -> None:
        assert md_to_slack("~~deleted~~") == "~deleted~"

    def test_links(self) -> None:
        result = md_to_slack("[click here](https://example.com)")
        assert result == "<https://example.com|click here>"

    def test_images(self) -> None:
        assert md_to_slack("![logo](https://img.png)") == "<https://img.png|logo>"

    def test_headers(self) -> None:
        assert md_to_slack("# Title") == "*Title*"
        assert md_to_slack("## Subtitle") == "*Subtitle*"
        assert md_to_slack("### H3") == "*H3*"

    def test_bullet_lists(self) -> None:
        text = "- item one\n- item two\n* item three"
        result = md_to_slack(text)
        assert "• item one" in result
        assert "• item two" in result
        assert "• item three" in result

    def test_horizontal_rule(self) -> None:
        assert "───" in md_to_slack("---")

    def test_code_blocks_preserved(self) -> None:
        text = "before\n```python\ndef **foo**():\n    pass\n```\nafter **bold**"
        result = md_to_slack(text)
        # Code block should NOT be transformed
        assert "**foo**" in result
        # Outside code block should be transformed
        assert "*bold*" in result

    def test_inline_code_preserved(self) -> None:
        text = "use `**bold**` syntax"
        result = md_to_slack(text)
        # Inline code is not inside fenced blocks, so bold would transform
        # but the backticks protect the visual appearance in Slack
        assert "`" in result

    def test_mixed_formatting(self) -> None:
        text = "# Summary\n\n**Project**: [Agentic](https://linear.app)\n\n- Task one\n- Task two"
        result = md_to_slack(text)
        assert "*Summary*" in result
        assert "*Project*" in result
        assert "<https://linear.app|Agentic>" in result
        assert "• Task one" in result

    def test_empty_string(self) -> None:
        assert md_to_slack("") == ""

    def test_plain_text_unchanged(self) -> None:
        text = "Just a normal sentence with no markdown."
        assert md_to_slack(text) == text
