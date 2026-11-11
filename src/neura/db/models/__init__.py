"""Database model dataclasses."""

from __future__ import annotations

from neura.db.models.automation import (
    Automation,
    AutomationRun,
    AutomationScope,
    AutomationStatus,
)
from neura.db.models.code_session import (
    CodeSession,
    CodeSessionEvent,
    CodeSessionRuntime,
    CodeSessionStatus,
    CodeSessionTriggerSource,
)
from neura.db.models.conversation import (
    Conversation,
    ConversationMessage,
    ConversationMessageFeedback,
    MessageRole,
    MessageStatus,
)
from neura.db.models.outreach_lead import (
    LeadStatus,
    OutreachLead,
    OutreachLeadContact,
    OutreachLeadLink,
    OutreachLeadList,
    OutreachLeadTouch,
    TouchChannel,
)
from neura.db.models.user import User
from neura.db.models.user_api_token import (
    ApiTokenCapExceededError,
    UserApiToken,
)
from neura.db.models.website_inquiry import (
    WebsiteInquiry,
    WebsiteInquiryFormType,
    WebsiteInquiryProcessingStatus,
)

__all__ = [
    "Automation",
    "AutomationRun",
    "AutomationScope",
    "AutomationStatus",
    "CodeSession",
    "CodeSessionEvent",
    "CodeSessionRuntime",
    "CodeSessionStatus",
    "CodeSessionTriggerSource",
    "Conversation",
    "ConversationMessage",
    "ConversationMessageFeedback",
    "MessageRole",
    "MessageStatus",
    "User",
    "UserApiToken",
    "ApiTokenCapExceededError",
    "LeadStatus",
    "OutreachLead",
    "OutreachLeadContact",
    "OutreachLeadLink",
    "OutreachLeadList",
    "OutreachLeadTouch",
    "TouchChannel",
    "WebsiteInquiry",
    "WebsiteInquiryFormType",
    "WebsiteInquiryProcessingStatus",
]
