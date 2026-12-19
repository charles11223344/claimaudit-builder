"""Fetch.ai uAgents + official Agent Chat Protocol entrypoint for ClaimAudit.

Run locally or connect to Agentverse mailbox for ASI:One discovery:
    pip install -r fetchai_agent/requirements.txt
    CLAIMAUDIT_API_BASE_URL=https://claimaudit-builder.me \\
    FETCHAI_AGENT_SEED="your-stable-secret-seed" \\
    python -m fetchai_agent.agent

See docs/FETCHAI_INTEGRATION.md for Agentverse registration and ASI:One setup.
"""

from __future__ import annotations

import argparse
import asyncio
import inspect
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv

from .service import AgentConfig, ClaimAuditAgentService, format_help_markdown

logger = logging.getLogger(__name__)


def _build_chat_reply(text: str, *, end_session: bool = False):
    from uagents_core.contrib.protocols.chat import (
        ChatMessage,
        EndSessionContent,
        TextContent,
    )

    content: list = [TextContent(type="text", text=text)]
    if end_session:
        content.append(EndSessionContent(type="end-session"))
    return ChatMessage(
        timestamp=datetime.now(timezone.utc),
        msg_id=uuid4(),
        content=content,
    )


def create_uagent(config: AgentConfig | None = None):
    """Construct the Fetch.ai uAgent with official Agent Chat Protocol manifest publishing."""
    try:
        from uagents import Agent, Context, Protocol
        from uagents_core.contrib.protocols.chat import (
            ChatAcknowledgement,
            ChatMessage,
            EndSessionContent,
            StartSessionContent,
            TextContent,
            chat_protocol_spec,
        )
    except ImportError as exc:
        raise RuntimeError(
            "Fetch.ai uAgents packages are not installed. Run "
            "'pip install -r fetchai_agent/requirements.txt' (Python 3.11–3.13 recommended)."
        ) from exc

    resolved_config = config or AgentConfig.from_env()
    service = ClaimAuditAgentService(resolved_config)

    agent_name = (os.getenv("FETCHAI_AGENT_NAME") or "claimaudit-verifier").strip()
    agent_seed = (os.getenv("FETCHAI_AGENT_SEED") or "").strip()
    if not agent_seed:
        raise RuntimeError(
            "FETCHAI_AGENT_SEED is required to derive a deterministic Agentverse address."
        )
    agent_port = int(os.getenv("FETCHAI_AGENT_PORT") or "8005")
    use_mailbox = (os.getenv("FETCHAI_USE_MAILBOX") or "true").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    agent_endpoint = (os.getenv("FETCHAI_AGENT_ENDPOINT") or "").strip()
    mark_inactive_on_shutdown = (
        os.getenv("FETCHAI_MARK_INACTIVE_ON_SHUTDOWN") or "false"
    ).strip().lower() in {"1", "true", "yes"}
    status_heartbeat_seconds = max(
        60.0,
        float(os.getenv("FETCHAI_STATUS_HEARTBEAT_SECONDS") or "900"),
    )
    startup_reassert_delay_seconds = max(
        0.0,
        float(os.getenv("FETCHAI_STARTUP_REASSERT_DELAY_SECONDS") or "45"),
    )
    readme_path = Path(__file__).resolve().parent / "AGENTVERSE_README.md"

    agent_kwargs: dict = {
        "name": agent_name,
        "seed": agent_seed,
        "port": agent_port,
        "mailbox": use_mailbox,
        "publish_agent_details": True,
    }
    if "mark_inactive_on_shutdown" in inspect.signature(Agent.__init__).parameters:
        agent_kwargs["mark_inactive_on_shutdown"] = mark_inactive_on_shutdown
    if agent_endpoint and not use_mailbox:
        agent_kwargs["endpoint"] = [agent_endpoint]
    if readme_path.is_file():
        agent_kwargs["readme_path"] = str(readme_path)

    agent = Agent(**agent_kwargs)
    chat_proto = Protocol(spec=chat_protocol_spec)

    async def _refresh_active_status() -> None:
        updater = getattr(agent, "_update_agent_status", None)
        if callable(updater):
            await updater(active=True)

    @agent.on_event("startup")
    async def _on_startup(ctx: Context) -> None:
        ctx.logger.info("ClaimAudit Fetch.ai agent started.")
        ctx.logger.info("Agent address: %s", agent.address)
        ctx.logger.info("ClaimAudit API target: %s", resolved_config.api_base_url)

    heartbeat_state = {"first_tick": True}

    @agent.on_interval(period=status_heartbeat_seconds)
    async def _active_status_heartbeat(ctx: Context) -> None:
        # On the first tick, wait briefly so any retiring replica from a rolling
        # deployment finishes shutting down before we re-assert active=True.
        if heartbeat_state["first_tick"]:
            heartbeat_state["first_tick"] = False
            if startup_reassert_delay_seconds > 0:
                await asyncio.sleep(startup_reassert_delay_seconds)
        try:
            await _refresh_active_status()
        except Exception as exc:
            ctx.logger.warning("Failed to refresh active registration status: %s", exc)

    @chat_proto.on_message(ChatMessage)
    async def _handle_chat_message(ctx: Context, sender: str, msg: ChatMessage) -> None:
        # Always acknowledge immediately per official Agent Chat Protocol spec
        await ctx.send(
            sender,
            ChatAcknowledgement(
                timestamp=datetime.now(timezone.utc),
                acknowledged_msg_id=msg.msg_id,
            ),
        )

        text_parts: list[str] = []
        session_started = False
        session_ended = False

        for item in msg.content:
            if isinstance(item, StartSessionContent):
                session_started = True
            elif isinstance(item, EndSessionContent):
                session_ended = True
            elif isinstance(item, TextContent) and item.text:
                text_parts.append(item.text)

        if session_ended and not text_parts:
            service.clear_session(sender)
            await ctx.send(
                sender,
                _build_chat_reply(
                    "Session closed and cleared. Send a new document URL or pasted claims whenever you need an audit.",
                    end_session=True,
                ),
            )
            return

        combined_text = "\n".join(text_parts).strip()
        if session_started and not combined_text:
            await ctx.send(
                sender,
                _build_chat_reply(
                    format_help_markdown(resolved_config.public_web_url),
                ),
            )
            return

        reply = await service.handle_message(sender=sender, text=combined_text)
        await ctx.send(
            sender,
            _build_chat_reply(reply.markdown, end_session=(reply.action == "reset")),
        )

    @chat_proto.on_message(ChatAcknowledgement)
    async def _handle_ack(ctx: Context, sender: str, msg: ChatAcknowledgement) -> None:
        ctx.logger.debug(
            "Received ChatAcknowledgement from %s for %s",
            sender,
            msg.acknowledged_msg_id,
        )

    # Publish chat protocol manifest so ASI:One can discover and route queries
    agent.include(chat_proto, publish_manifest=True)
    return agent


def main() -> int:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    logging.basicConfig(level=logging.INFO)

    parser = argparse.ArgumentParser(
        description="Run the ClaimAudit Fetch.ai uAgent (Agent Chat Protocol / ASI:One)."
    )
    parser.add_argument(
        "--check-imports",
        action="store_true",
        help="Verify that uagents and Agent Chat Protocol dependencies are importable.",
    )
    args = parser.parse_args()

    if args.check_imports:
        try:
            import uagents  # noqa: F401
            from uagents_core.contrib.protocols.chat import chat_protocol_spec  # noqa: F401
        except ImportError as exc:
            print(f"[MISSING] {exc}", file=sys.stderr)
            return 2
        print("[OK] uagents and uagents_core.contrib.protocols.chat are available.")
        return 0

    try:
        agent = create_uagent()
    except RuntimeError as exc:
        print(f"[CONFIG ERROR] {exc}", file=sys.stderr)
        return 2
    agent.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
