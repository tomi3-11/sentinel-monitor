import sys

import pytest

from monitor import cli
from monitor.checker import SiteResult
from monitor.cli import init_config, print_table
from monitor.config import AppConfig, SiteConfig


@pytest.mark.parametrize("flag", ["--help", "--version"])
def test_information_flags_exit_without_monitoring(flag, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["sentinel", flag])

    def unexpected(*args, **kwargs):
        pytest.fail("Information flags should exit before loading config or running checks")

    monkeypatch.setattr(cli, "load_config", unexpected)
    monkeypatch.setattr(cli, "run_all_checks", unexpected)

    with pytest.raises(SystemExit) as exc:
        cli.main()

    assert exc.value.code == 0
    output = capsys.readouterr()
    assert output.err == ""
    if flag == "--version":
        assert output.out == f"sentinel {cli.__version__}\n"
    else:
        assert "usage: sentinel" in output.out
        assert "--config" in output.out
        assert "--version" in output.out


def _run_main_capturing_config_path(monkeypatch, argv):
    """Run main() with the checks stubbed out and return the config path it loaded."""
    loaded = []

    def fake_load_config(path):
        loaded.append(path)
        return AppConfig(sites=[SiteConfig(name="Example", url="https://example.com")])

    async def fake_run_all_checks(sites, timeout):
        return []

    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(cli, "load_config", fake_load_config)
    monkeypatch.setattr(cli, "run_all_checks", fake_run_all_checks)
    monkeypatch.setattr(cli, "print_table", lambda results: None)

    cli.main()

    assert len(loaded) == 1
    return loaded[0]


def test_config_defaults_to_targets_yaml(monkeypatch):
    """Without a flag or SENTINEL_CONFIG, the config is ./targets.yaml."""
    monkeypatch.delenv("SENTINEL_CONFIG", raising=False)

    assert _run_main_capturing_config_path(monkeypatch, ["sentinel"]) == "targets.yaml"


def test_config_uses_sentinel_config_env_var(monkeypatch):
    """SENTINEL_CONFIG is used when -c is not passed."""
    monkeypatch.setenv("SENTINEL_CONFIG", "/etc/sentinel/targets.yaml")

    path = _run_main_capturing_config_path(monkeypatch, ["sentinel"])

    assert path == "/etc/sentinel/targets.yaml"


def test_config_flag_overrides_sentinel_config_env_var(monkeypatch):
    """-c / --config always wins over SENTINEL_CONFIG."""
    monkeypatch.setenv("SENTINEL_CONFIG", "/etc/sentinel/targets.yaml")

    path = _run_main_capturing_config_path(
        monkeypatch, ["sentinel", "-c", "/other/targets.yaml"]
    )

    assert path == "/other/targets.yaml"


def test_empty_sentinel_config_env_var_is_ignored(monkeypatch):
    """An empty SENTINEL_CONFIG falls back to the default path."""
    monkeypatch.setenv("SENTINEL_CONFIG", "")

    assert _run_main_capturing_config_path(monkeypatch, ["sentinel"]) == "targets.yaml"


def test_init_creates_file(tmp_path, monkeypatch):
    """sentinel init creates a targets.yaml with example content."""
    monkeypatch.chdir(tmp_path)

    init_config()

    config_file = tmp_path / "targets.yaml"
    assert config_file.exists()
    content = config_file.read_text()
    assert "sites:" in content
    assert "settings:" in content


def test_init_warns_if_exists(tmp_path, monkeypatch, capsys):
    """Sentinel init does not overwrite an existing targets.yaml."""
    monkeypatch.chdir(tmp_path)

    config_file = tmp_path / "targets.yaml"
    config_file.write_text("original content")

    init_config()

    captured = capsys.readouterr()
    assert "already exists" in captured.out
    assert config_file.read_text() == "original content"



def test_print_table_does_not_duplicate_tls_verification_error(capsys):
    """A TLS handshake failure is shown once, using the SSL inspection result."""
    result = SiteResult(
        name="ITS",
        url="https://its.example.com",
        is_up=False,
        status_code=0,
        response_time_ms=25.0,
        ssl_days_left=-5,
        error_msg=(
            "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: "
            "self-signed certificate in certificate chain (_ssl.c:1032)"
        ),
        ssl_validation_error=(
            "self-signed certificate in certificate chain"
        ),
        is_reachable=False,
    )

    print_table([result])
    output = capsys.readouterr().out

    assert output.count("self-signed certificate in certificate chain") == 1
    assert "Error:" not in output
    assert "[ITS] TLS validation failed" in output



def test_print_table_separates_diagnostics_from_site_rows(capsys):
    """Diagnostics are grouped below the table rather than splitting site rows."""
    results = [
        SiteResult(
            name="Example",
            url="https://example.com",
            is_up=True,
            status_code=200,
            response_time_ms=20.0,
            ssl_days_left=30,
            is_reachable=True,
        ),
        SiteResult(
            name="ITS",
            url="https://its.example.com",
            is_up=False,
            status_code=0,
            response_time_ms=25.0,
            ssl_days_left=-5,
            error_msg="connection failed",
            ssl_validation_error="self-signed certificate",
            is_reachable=False,
        ),
    ]

    print_table(results)
    output = capsys.readouterr().out

    table_end = output.index("\nDiagnostics")
    diagnostics_start = output.index("[ITS] TLS validation failed")

    assert output.index("Example") < table_end
    assert output.index("ITS") < table_end
    assert table_end < diagnostics_start
    assert "connection failed" not in output  # TLS validation is the useful diagnosis.
    assert "self-signed certificate" in output


def test_print_table_omits_empty_diagnostics_section(capsys):
    """A clean run should show only the site table."""
    result = SiteResult(
        name="Example",
        url="https://example.com",
        is_up=True,
        status_code=200,
        response_time_ms=20.0,
        ssl_days_left=30,
        is_reachable=True,
    )

    print_table([result])
    output = capsys.readouterr().out

    assert "Diagnostics" not in output


class _StubTerminal:
    """Minimal deterministic terminal stub for isolated print_table tests."""

    def __init__(self, width: int):
        self.width = width

    def length(self, text: str) -> int:
        return len(text)

    def __getattr__(self, _name: str):
        return lambda text: text


def test_print_table_renders_up_down_and_http_error_statuses(monkeypatch, capsys):
    """Healthy, unreachable, and HTTP error results show their respective status and code."""
    monkeypatch.setattr(cli, "term", _StubTerminal(width=120))
    results = [
        SiteResult(
            name="Healthy",
            url="https://healthy.example.com",
            is_up=True,
            status_code=200,
            response_time_ms=42.5,
            ssl_days_left=60,
            is_reachable=True,
        ),
        SiteResult(
            name="Unreachable",
            url="https://down.example.com",
            is_up=False,
            status_code=0,
            response_time_ms=0.0,
            ssl_days_left="Unavailable",
            error_msg="connection refused",
            is_reachable=False,
        ),
        SiteResult(
            name="ServerErr",
            url="https://err.example.com",
            is_up=False,
            status_code=503,
            response_time_ms=123.456,
            ssl_days_left=45,
            is_reachable=True,
        ),
    ]

    print_table(results)
    output = capsys.readouterr().out
    lines = [line for line in output.splitlines() if " | " in line]

    assert len(lines) == 4  # header + 3 rows
    assert "UP" in lines[1] and "200" in lines[1]
    assert "DOWN" in lines[2] and "| -" in lines[2]
    assert "HTTP ERROR" in lines[3] and "503" in lines[3]
    assert "[Unreachable] Request failed" in output
    assert "connection refused" in output


@pytest.mark.parametrize(
    ("response_time_ms", "expected"),
    [
        (89.2, "89.20ms"),
        (0.0, "0.00ms"),
        (12.345, "12.35ms"),
        (100, "100.00ms"),
    ],
)
def test_print_table_formats_response_time_to_two_decimals(
    monkeypatch, capsys, response_time_ms, expected
):
    """Response times are always formatted with exactly two decimal places."""
    monkeypatch.setattr(cli, "term", _StubTerminal(width=120))
    result = SiteResult(
        name="Timing",
        url="https://timing.example.com",
        is_up=True,
        status_code=200,
        response_time_ms=response_time_ms,
        ssl_days_left=90,
        is_reachable=True,
    )

    print_table([result])
    output = capsys.readouterr().out

    assert expected in output


def test_print_table_shows_url_column_when_wide_and_truncates_long_url(monkeypatch, capsys):
    """Terminals with width >= 100 render the URL column and truncate overflowing URLs."""
    monkeypatch.setattr(cli, "term", _StubTerminal(width=100))
    long_url = "https://example.com/" + "a" * 80
    result = SiteResult(
        name="WideSite",
        url=long_url,
        is_up=True,
        status_code=200,
        response_time_ms=15.0,
        ssl_days_left=40,
        is_reachable=True,
    )

    print_table([result])
    output = capsys.readouterr().out
    lines = [line for line in output.splitlines() if " | " in line]

    assert "URL" in lines[0]
    assert "…" in lines[1]
    assert long_url not in lines[1]


def test_print_table_hides_url_column_when_narrow_and_truncates_long_name(
    monkeypatch, capsys
):
    """Terminals with width < 100 omit the URL column and truncate overflowing site names."""
    monkeypatch.setattr(cli, "term", _StubTerminal(width=99))
    long_name = "VeryLongServiceNameExceedingColumnWidth"
    result = SiteResult(
        name=long_name,
        url="https://narrow.example.com",
        is_up=True,
        status_code=200,
        response_time_ms=15.0,
        ssl_days_left=40,
        is_reachable=True,
    )

    print_table([result])
    output = capsys.readouterr().out
    lines = [line for line in output.splitlines() if " | " in line]

    assert "URL" not in lines[0]
    assert "https://narrow.example.com" not in output
    assert "…" in lines[1]
    assert long_name not in lines[1]


def test_print_table_defaults_to_wide_layout_when_terminal_width_is_zero(
    monkeypatch, capsys
):
    """A zero terminal width falls back to 120 columns and includes the URL column."""
    monkeypatch.setattr(cli, "term", _StubTerminal(width=0))
    result = SiteResult(
        name="Fallback",
        url="https://example.com",
        is_up=True,
        status_code=200,
        response_time_ms=10.0,
        ssl_days_left=50,
        is_reachable=True,
    )

    print_table([result])
    output = capsys.readouterr().out

    assert "URL" in output
    assert "https://example.com" in output


@pytest.mark.parametrize(
    ("ssl_days_left", "ssl_validation_error", "ssl_metadata_error", "expected_cell"),
    [
        (45, None, None, "45 days"),
        (15, None, None, "15 days (WARN)"),
        (3, None, None, "3 days (CRITICAL)"),
        (12, "hostname mismatch", None, "12 days (INVALID)"),
        ("N/A", None, "Not HTTPS", "N/A"),
        ("Unavailable", None, "handshake timed out", "Unavailable"),
    ],
)
def test_print_table_renders_ssl_expiry_states_and_diagnostics(
    monkeypatch,
    capsys,
    ssl_days_left,
    ssl_validation_error,
    ssl_metadata_error,
    expected_cell,
):
    """SSL expiry thresholds, invalid markers, and metadata errors render accurately."""
    monkeypatch.setattr(cli, "term", _StubTerminal(width=120))
    result = SiteResult(
        name="TlsSite",
        url="https://tls.example.com",
        is_up=True,
        status_code=200,
        response_time_ms=25.0,
        ssl_days_left=ssl_days_left,
        ssl_validation_error=ssl_validation_error,
        ssl_metadata_error=ssl_metadata_error,
        is_reachable=True,
    )

    print_table([result])
    output = capsys.readouterr().out

    assert expected_cell in output
    if ssl_validation_error:
        assert "[TlsSite] TLS validation failed" in output
        assert ssl_validation_error in output
    elif ssl_metadata_error == "Not HTTPS":
        assert "Diagnostics" not in output
    elif ssl_metadata_error:
        assert "[TlsSite] SSL metadata unavailable" in output
        assert ssl_metadata_error in output
    else:
        assert "Diagnostics" not in output
