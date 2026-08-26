"""Channel abstraction: one brain, many transports."""
from .base import BaseChannel, ChannelMessage, ConversationStore
from .whatsapp import WhatsAppChannel

__all__ = ["BaseChannel", "ChannelMessage", "ConversationStore", "WhatsAppChannel"]
