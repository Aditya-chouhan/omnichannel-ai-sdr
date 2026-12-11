"""Omnichannel AI SDR: Unified multi-channel outbound & AI reply triage engine."""

__version__ = "1.0.0"

from .models import (
    Channel,
    ChannelPolicy,
    DraftAction,
    Lead,
    Message,
    PipelineStage,
    ReplyIntent,
)
from .engine import OmnichannelSDREngine

__all__ = [
    "Channel",
    "ChannelPolicy",
    "DraftAction",
    "Lead",
    "Message",
    "OmnichannelSDREngine",
    "PipelineStage",
    "ReplyIntent",
]
