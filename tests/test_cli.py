"""Integration tests for scroll CLI."""

import json
import re
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock

from click.testing import CliRunner

from scroll.cli import cli
from scroll.store import ScrollEntry, entry_to_markdown


def _make_repo(num_commits=3):
    """Create a temp git repo."""
    td = tempfile.mkdtemp()
    repo = Path(td)
    subprocess.run(["git", "init", str(repo)], capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t.com"], capture_output=True)

    for i in range(1, num_commits + 1):
        (repo / f"file{i}.txt").write_text(f"content {i}")
        subprocess.run(["git", "-C", str(repo), "add", "."], capture_output=True)
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-m", f"feat: add feature {i}\n\nDetailed description of feature {i}."],
            capture_output=True,
        )
    return repo


MOCK_EXTRACTION = [
    {
        "entry_type": "decision",
        "title": "Add feature 3 as the primary capability",
        "tags": ["feature", "architecture"],
        "body": "## Context\nNeeded new capability.\n\n## Choice\nFeature 3.\n\n## Reasoning\nBest fit.\n\n## Alternatives Considered\nFeature 4.",
        "confidence": "high",
        "source_commits": ["abc1234"],
    },
    {
        "entry_type": "learning",
        "title": "Feature iteration requires incremental commits",
        "tags": ["process", "git"],
        "body": "## Context\nBuilding features.\n\n## What Happened\nSmall commits worked better.\n\n## Insight\nIncremental is better.\n\n## Applies To\nAll feature work.",
        "confidence": "medium",
        "source_commits": ["def5678"],
    },
]


def _mock_extract(commits_text, model="claude-sonnet-4-6"):
    source_refs = re.findall(r"\[([0-9a-f]{7,40})\]", commits_text)
    entries = []
    for index, entry in enumerate(MOCK_EXTRACTION):
        copied = dict(entry)
        copied["source_commits"] = [source_refs[index % len(source_refs)]]
        entries.append(copied)
    return entries


def _mock_unverified_extract(commits_text, model="claude-sonnet-4-6"):
    entry = dict(MOCK_EXTRACTION[0])
    entry["source_commits"] = ["deadbeef"]
    return [entry]


def _write_scroll_entry(repo: Path, entry: ScrollEntry):
    entries_dir = repo / ".scroll" / "entries"
    entries_dir.mkdir(parents=True, exist_ok=True)
    (entries_dir / f"{entry.id}.md").write_text(entry_to_markdown(entry), encoding="utf-8")


def _long_body():
    return "## Context\n" + " ".join(["substantive content here"] * 10)


def test_init_creates_directory():
    repo = _make_repo(1)
    runner = CliRunner()
    result = runner.invoke(cli, ["-r", str(repo), "init"])
    assert result.exit_code == 0
    assert (repo / ".scroll" / "entries").is_dir()


@patch("scroll.cli.extract_knowledge", side_effect=_mock_extract)
def test_ingest_saves_entries(mock_extract):
    repo = _make_repo(3)
    runner = CliRunner()
    runner.invoke(cli, ["-r", str(repo), "init"])
    result = runner.invoke(cli, ["-r", str(repo), "ingest"])

    assert result.exit_code == 0
    assert "Saved 2 entries" in result.output
    assert (repo / ".scroll" / "entries" / "DEC-001.md").exists()
    assert (repo / ".scroll" / "entries" / "LRN-001.md").exists()


@patch("scroll.cli.extract_knowledge", side_effect=_mock_extract)
def test_ingest_twice_deduplicates(mock_extract):
    repo = _make_repo(3)
    runner = CliRunner()
    runner.invoke(cli, ["-r", str(repo), "init"])

    # First ingest
    result1 = runner.invoke(cli, ["-r", str(repo), "ingest"])
    assert "Saved 2 entries" in result1.output

    # Second ingest (--full to bypass incremental, test dedup layer)
    result2 = runner.invoke(cli, ["-r", str(repo), "ingest", "--full"])
    assert "duplicate" in result2.output.lower() or "Nothing new" in result2.output


@patch("scroll.cli.extract_knowledge", side_effect=_mock_extract)
def test_incremental_skips_processed(mock_extract):
    repo = _make_repo(3)
    runner = CliRunner()
    runner.invoke(cli, ["-r", str(repo), "init"])

    # First ingest processes all 3 commits
    runner.invoke(cli, ["-r", str(repo), "ingest"])

    # Second ingest — no new commits
    result = runner.invoke(cli, ["-r", str(repo), "ingest"])
    assert "Nothing new" in result.output


@patch("scroll.cli.extract_knowledge", side_effect=_mock_extract)
def test_list_shows_entries(mock_extract):
    repo = _make_repo(3)
    runner = CliRunner()
    runner.invoke(cli, ["-r", str(repo), "init"])
    runner.invoke(cli, ["-r", str(repo), "ingest"])

    result = runner.invoke(cli, ["-r", str(repo), "list"])
    assert "DEC-001" in result.output
    assert "LRN-001" in result.output


@patch("scroll.cli.extract_knowledge", side_effect=_mock_extract)
def test_list_filters_by_type(mock_extract):
    repo = _make_repo(3)
    runner = CliRunner()
    runner.invoke(cli, ["-r", str(repo), "init"])
    runner.invoke(cli, ["-r", str(repo), "ingest"])

    result = runner.invoke(cli, ["-r", str(repo), "list", "-t", "decision"])
    assert "DEC-001" in result.output
    assert "LRN-001" not in result.output


@patch("scroll.cli.extract_knowledge", side_effect=_mock_extract)
def test_search_finds_entries(mock_extract):
    repo = _make_repo(3)
    runner = CliRunner()
    runner.invoke(cli, ["-r", str(repo), "init"])
    runner.invoke(cli, ["-r", str(repo), "ingest"])

    result = runner.invoke(cli, ["-r", str(repo), "search", "incremental"])
    assert "LRN-001" in result.output


@patch("scroll.cli.extract_knowledge", side_effect=_mock_extract)
def test_show_displays_full_entry(mock_extract):
    repo = _make_repo(3)
    runner = CliRunner()
    runner.invoke(cli, ["-r", str(repo), "init"])
    runner.invoke(cli, ["-r", str(repo), "ingest"])

    result = runner.invoke(cli, ["-r", str(repo), "show", "DEC-001"])
    assert "decision" in result.output
    assert "## Context" in result.output


@patch("scroll.cli.extract_knowledge", side_effect=_mock_extract)
def test_stats_shows_summary(mock_extract):
    repo = _make_repo(3)
    runner = CliRunner()
    runner.invoke(cli, ["-r", str(repo), "init"])
    runner.invoke(cli, ["-r", str(repo), "ingest"])

    result = runner.invoke(cli, ["-r", str(repo), "stats"])
    assert "Total entries: 2" in result.output
    assert "decision: 1" in result.output
    assert "learning: 1" in result.output


@patch("scroll.cli.extract_knowledge", side_effect=Exception("API rate limit"))
def test_api_failure_saves_nothing_gracefully(mock_extract):
    repo = _make_repo(3)
    runner = CliRunner()
    runner.invoke(cli, ["-r", str(repo), "init"])

    result = runner.invoke(cli, ["-r", str(repo), "ingest"])
    assert "failed" in result.output.lower() or "Extraction failed" in result.output


@patch("scroll.cli.extract_knowledge", side_effect=_mock_unverified_extract)
def test_ingest_skips_unverified_source_refs(mock_extract):
    repo = _make_repo(3)
    runner = CliRunner()
    runner.invoke(cli, ["-r", str(repo), "init"])

    result = runner.invoke(cli, ["-r", str(repo), "ingest"])

    assert result.exit_code == 0
    assert "skipped (unverified)" in result.output
    assert "Skipped 1 invalid entries." in result.output
    assert not any((repo / ".scroll" / "entries").glob("*.md"))


@patch("scroll.cli.extract_knowledge", side_effect=_mock_extract)
def test_ingest_dry_run_previews_without_extracting(mock_extract):
    repo = _make_repo(3)
    runner = CliRunner()
    runner.invoke(cli, ["-r", str(repo), "init"])

    result = runner.invoke(cli, ["-r", str(repo), "ingest", "--dry-run"])

    assert result.exit_code == 0
    assert "DRY RUN" in result.output
    assert "New commits: 3" in result.output
    assert "New PRs: 0" in result.output
    assert "New issues: 0" in result.output
    assert "Extraction batches: 1 (commits: 1, PRs: 0, issues: 0)" in result.output
    assert "Estimated input tokens" in result.output
    assert "Estimated input cost" in result.output
    assert "approximate" in result.output.lower()

    match = re.search(r"Estimated input tokens: ~([\d,]+)", result.output)
    assert match and int(match.group(1).replace(",", "")) > 0

    # No API call made, nothing written
    mock_extract.assert_not_called()
    assert not any((repo / ".scroll" / "entries").glob("*.md"))
    assert not (repo / ".scroll" / "state.json").exists()


@patch("scroll.cli.extract_knowledge", side_effect=_mock_extract)
def test_ingest_dry_run_respects_incremental_state(mock_extract):
    repo = _make_repo(3)
    runner = CliRunner()
    runner.invoke(cli, ["-r", str(repo), "init"])

    # Real ingest processes everything and records state
    runner.invoke(cli, ["-r", str(repo), "ingest"])
    mock_extract.reset_mock()

    entries_before = sorted(p.name for p in (repo / ".scroll" / "entries").glob("*.md"))
    state_before = (repo / ".scroll" / "state.json").read_text(encoding="utf-8")

    result = runner.invoke(cli, ["-r", str(repo), "ingest", "--dry-run"])

    assert result.exit_code == 0
    assert "Incremental mode" in result.output
    assert "New commits: 0" in result.output
    assert "Nothing new would be processed." in result.output
    mock_extract.assert_not_called()

    # State and entries untouched by the dry run
    entries_after = sorted(p.name for p in (repo / ".scroll" / "entries").glob("*.md"))
    state_after = (repo / ".scroll" / "state.json").read_text(encoding="utf-8")
    assert entries_after == entries_before
    assert state_after == state_before

    # --full ignores state, same as a normal run, still without writing
    result_full = runner.invoke(cli, ["-r", str(repo), "ingest", "--dry-run", "--full"])
    assert result_full.exit_code == 0
    assert "New commits: 3" in result_full.output
    assert state_before == (repo / ".scroll" / "state.json").read_text(encoding="utf-8")


@patch("scroll.cli.extract_knowledge", side_effect=_mock_extract)
def test_ingest_dry_run_counts_pr_and_issue_batches(mock_extract):
    from scroll.github_reader import PullRequest, Issue

    repo = _make_repo(2)
    runner = CliRunner()
    runner.invoke(cli, ["-r", str(repo), "init"])

    prs = [
        PullRequest(number=n, title=f"PR {n}", body=f"Body of PR {n}", author="dev",
                    created_at="2026-01-01", merged_at="2026-01-02")
        for n in range(1, 4)
    ]
    issues = [
        Issue(number=n, title=f"Issue {n}", body=f"Body of issue {n}", author="dev",
              created_at="2026-01-01")
        for n in range(1, 4)
    ]

    with patch("scroll.github_reader.check_gh_available", return_value=(True, "ok")), \
         patch("scroll.github_reader.read_pull_requests", return_value=prs), \
         patch("scroll.github_reader.read_issues", return_value=issues):
        result = runner.invoke(
            cli, ["-r", str(repo), "ingest", "--dry-run", "--github", "-b", "10"],
        )

    assert result.exit_code == 0
    assert "New commits: 2" in result.output
    assert "New PRs: 3" in result.output
    assert "New issues: 3" in result.output
    # batch_size // 5 = 2 per PR/issue batch -> 3 items make 2 batches each
    assert "Extraction batches: 5 (commits: 1, PRs: 2, issues: 2)" in result.output
    mock_extract.assert_not_called()
    assert not any((repo / ".scroll" / "entries").glob("*.md"))
    assert not (repo / ".scroll" / "state.json").exists()


@patch("scroll.cli.extract_knowledge", side_effect=_mock_extract)
def test_ingest_dry_run_github_only_skips_commits(mock_extract):
    repo = _make_repo(3)
    runner = CliRunner()
    runner.invoke(cli, ["-r", str(repo), "init"])

    with patch("scroll.github_reader.check_gh_available", return_value=(True, "ok")), \
         patch("scroll.github_reader.read_pull_requests", return_value=[]), \
         patch("scroll.github_reader.read_issues", return_value=[]):
        result = runner.invoke(cli, ["-r", str(repo), "ingest", "--dry-run", "--github-only"])

    assert result.exit_code == 0
    assert "Reading git history" not in result.output
    assert "New commits: 0" in result.output
    assert "New PRs: 0" in result.output
    assert "Extraction batches: 0" in result.output
    mock_extract.assert_not_called()
    assert not (repo / ".scroll" / "state.json").exists()


def test_ingest_dry_run_requires_init():
    repo = _make_repo(1)
    runner = CliRunner()
    result = runner.invoke(cli, ["-r", str(repo), "ingest", "--dry-run"])
    assert result.exit_code == 1
    assert "Not initialized" in result.output


def test_deposit_cli_reports_quality_gate_without_mislabeling(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    engram = tmp_path / "engram"
    (engram / "entries").mkdir(parents=True)

    entry = ScrollEntry(
        id="DEC-001",
        type="decision",
        date="2026-03-30",
        title="Stale positive signals from old metadata inflate scores on abandoned packages",
        tags=["quality"],
        body=_long_body(),
        confidence="high",
        source_commits=["abc1234"],
        project="scroll",
    )
    _write_scroll_entry(repo, entry)
    (engram / "entries" / "LRN-023.md").write_text(
        "---\nid: LRN-023\ntype: learning\ndate: 2026-03-27\n"
        "tags: [test]\nstatus: active\n---\n\n"
        "# Stale positive signals from metadata inflate scores on dead packages\n\n"
        "Body text here.\n",
        encoding="utf-8",
    )

    runner = CliRunner()
    result = runner.invoke(cli, ["-r", str(repo), "deposit", "--engram-root", str(engram)])

    assert result.exit_code == 1
    assert "QUALITY: Skipped DEC-001: near-duplicate" in result.output
    assert "Skipped 1 quality-gated entries." in result.output
    assert "already-deposited" not in result.output
    assert not (engram / "entries" / "DEC-001.md").exists()


def test_deposit_cli_can_disable_quality_check(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    engram = tmp_path / "engram"
    (engram / "entries").mkdir(parents=True)

    entry = ScrollEntry(
        id="DEC-001",
        type="decision",
        date="2026-03-30",
        title="Short deliberate backfill",
        tags=["quality"],
        body="## Context\nShort.",
        confidence="high",
        source_commits=["abc1234"],
        project="scroll",
    )
    _write_scroll_entry(repo, entry)

    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["-r", str(repo), "deposit", "--engram-root", str(engram), "--no-quality-check"],
    )

    assert result.exit_code == 0
    assert "Deposited 1 entries into engram:" in result.output
    assert (engram / "entries" / "DEC-001.md").exists()
