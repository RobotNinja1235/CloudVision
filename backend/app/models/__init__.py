"""ORM model registry.

Importing this package registers every model on ``Base.metadata``. Alembic's
``env.py`` imports it, so a model that exists in code but is missing from a
migration becomes an autogenerate diff rather than a silent gap.

The conceptual layers of the schema:

============================  =====================================================
Layer                         Tables
============================  =====================================================
Source facts                  ``problem``, ``change_request``, ``incident``,
                              ``sc_req_item`` (ServiceNow internal names),
                              ``whatsapp_messages``
Provenance / import history   ``sync_runs``, ``sync_state``, ``source_imports``,
                              ``whatsapp_message_occurrences``
Normalised identity           ``source_records``, ``people``, ``org_units``,
                              ``teams``, ``dci_sites``, ``dci_links``
Correlation                   ``message_record_links``, ``conversation_groups``,
                              ``conversation_group_messages``
Derived CloudVision facts     the ``*_db`` columns on ``change_request``,
                              ``change_state_history``,
                              ``change_classifications``
Decisions made here           ``activity_approval_events`` - what the coordination
                              meeting approved; append-only, never a mirror column
Derived record facts          ``record_classifications``, ``incident_first_responses``,
                              ``request_item_variables`` - what a model decided about a
                              record, when a ticket was first answered, what a request's
                              form said; each keyed by the record it is about
Synchronised detail           ``activity_child_sources``, ``activity_child_rows``,
                              ``activity_attachment_files``, ``activity_child_state``
                              - the activity record's related tables and file
                              metadata, collected from ServiceNow in the background
============================  =====================================================
"""

from app.models.activity_children import (
    ActivityAttachmentContent,
    ActivityAttachmentFile,
    ActivityChildRow,
    ActivityChildSource,
    ActivityChildState,
)
from app.models.activity_coordination import ActivityApprovalEvent
from app.models.assistant import (
    AiConversation,
    AiMessage,
    AiMessageSource,
)
from app.models.change_analysis import (
    CHANGE_TYPE_SEED,
    ChangeClassification,
    ChangeStateHistory,
    ChangeTypeValue,
)
from app.models.changeforge import ChangeForgeCutover
from app.models.classification_memory import ClassificationDecision
from app.models.company_revision import CompanySearchRevision
from app.models.correlation import MessageRecordLink
from app.models.dci import DciLink, DciObservation, DciSite, GrafanaLastRequest
from app.models.knowledge import (
    CloudServiceDependency,
    CloudServiceKnowledge,
    Customer,
    CustomerSystem,
    CustomerSystemService,
)
from app.models.offline_knowledge import KnowledgeDocument, KnowledgeImport
from app.models.organization import (
    OrgRelationship,
    OrgUnit,
    Person,
    Team,
    TeamMembership,
)
from app.models.presence import ClientPresence
from app.models.record_facts import (
    IncidentFirstResponse,
    IncidentSla,
    IncidentSlaCheck,
    IncidentSlaResponse,
    RecordClassification,
    RecordFactStep,
    RequestItemVariables,
    SlaDefinition,
)
from app.models.search import SearchChunk, SearchDocument, SearchIndexGeneration
from app.models.servicenow import (
    CHANGE_TABLE,
    INCIDENT_TABLE,
    PROBLEM_TABLE,
    REQUEST_ITEM_TABLE,
    SERVICE_TABLE,
    SERVICENOW_INDEXED_TABLES,
    SERVICENOW_MIRROR_TABLES,
    ChangeRequest,
    CmdbCiService,
    Incident,
    Problem,
    RequestItem,
)
from app.models.servicenow_bootstrap import ServiceNowBootstrap
from app.models.servicenow_feed import ServiceNowFeedBaseline, ServiceNowFeedRow
from app.models.servicenow_general_sync import ServiceNowGeneralSync, ServiceNowGeneralSyncTable
from app.models.servicenow_handoff import ServiceNowHandoff
from app.models.servicenow_plans import (
    RequestVariable,
    ServiceNowDispatch,
    ServiceNowFence,
    ServiceNowLastRequest,
    ServiceNowRequestClaim,
    ServiceNowUser,
)
from app.models.sync import SourceImport, SourceRecord, SyncRun, SyncState
from app.models.whatsapp import (
    ConversationGroup,
    ConversationGroupMessage,
    WhatsAppMessage,
    WhatsAppMessageOccurrence,
)

#: CloudVision-derived columns living on the change mirror. Named here so the
#: distinction between source facts and local facts is testable, not just
#: documented.
CHANGE_DERIVED_COLUMNS = (
    "db_duration",
    "db_actual_start_date",
    "db_actual_end_date",
    "db_actual_duration",
    "db_actual_unused_percents",
    "db_actual_percents_exceeded",
    "db_delay_duration",
    "db_change_type",
)

__all__ = [
    "ActivityApprovalEvent",
    "ClientPresence",
    "ActivityAttachmentContent",
    "ActivityAttachmentFile",
    "ActivityChildRow",
    "ActivityChildSource",
    "ActivityChildState",
    "AiConversation",
    "AiMessage",
    "AiMessageSource",
    "CHANGE_DERIVED_COLUMNS",
    "CHANGE_TABLE",
    "CHANGE_TYPE_SEED",
    "INCIDENT_TABLE",
    "PROBLEM_TABLE",
    "REQUEST_ITEM_TABLE",
    "SERVICENOW_INDEXED_TABLES",
    "SERVICENOW_MIRROR_TABLES",
    "ChangeClassification",
    "ChangeForgeCutover",
    "ChangeRequest",
    "CmdbCiService",
    "SERVICE_TABLE",
    "ChangeStateHistory",
    "ChangeTypeValue",
    "ConversationGroup",
    "ConversationGroupMessage",
    "DciLink",
    "DciObservation",
    "DciSite",
    "GrafanaLastRequest",
    "Incident",
    "IncidentFirstResponse",
    "MessageRecordLink",
    "OrgRelationship",
    "OrgUnit",
    "CloudServiceDependency",
    "CloudServiceKnowledge",
    "CompanySearchRevision",
    "Customer",
    "CustomerSystem",
    "CustomerSystemService",
    "KnowledgeDocument",
    "KnowledgeImport",
    "Person",
    "Problem",
    "IncidentSla",
    "IncidentSlaCheck",
    "IncidentSlaResponse",
    "RecordClassification",
    "RecordFactStep",
    "RequestItem",
    "RequestItemVariables",
    "SlaDefinition",
    "SearchChunk",
    "SearchDocument",
    "SearchIndexGeneration",
    "SourceImport",
    "SourceRecord",
    "SyncRun",
    "RequestVariable",
    "ServiceNowDispatch",
    "ServiceNowFeedBaseline",
    "ServiceNowFeedRow",
    "ServiceNowGeneralSync",
    "ServiceNowGeneralSyncTable",
    "ClassificationDecision",
    "ServiceNowBootstrap",
    "ServiceNowHandoff",
    "ServiceNowFence",
    "ServiceNowLastRequest",
    "ServiceNowUser",
    "ServiceNowRequestClaim",
    "SyncState",
    "Team",
    "TeamMembership",
    "WhatsAppMessage",
    "WhatsAppMessageOccurrence",
]
