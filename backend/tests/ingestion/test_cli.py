import json

from app.ingestion import cli


def test_crawl_blocked_by_access_pause_returns_nonzero(monkeypatch, capsys):
    async def blocked_run(args, settings, repository):
        assert args.command == "crawl"
        assert settings.max_pages >= 1
        assert repository is not None
        return {
            "access_paused_jobs": {"www.au.bank.in": 54},
            "page_requests": 0,
        }

    def fake_repository(session_factory, *, retries, lease_seconds):
        assert session_factory is not None
        assert retries >= 0
        assert lease_seconds > 0
        return object()

    monkeypatch.setattr(cli, "_run_until_shutdown", blocked_run)
    monkeypatch.setattr(cli, "Repository", fake_repository)

    assert cli.main(["crawl", "--limit", "5"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["access_paused_jobs"] == {"www.au.bank.in": 54}
