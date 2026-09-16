"""The knowledge API's shape, asserted against the route table itself.

No database here. What is being checked is the contract a reader would
otherwise have to take on trust from a docstring: which paths exist, which
verbs they accept, and what the response models are able to carry.

The central claim is a negative one - CloudVision cannot write ServiceNow - and
negatives are exactly what documentation is worst at holding. A comment saying
"read only" survives the commit that adds a write endpoint; this does not.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI

from app.schemas.company_knowledge import (
    KnowledgeDocumentSummary,
    ServiceKnowledgeWrite,
    ServiceLinkWrite,
    ServiceSummary,
)

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

#: Columns that belong to ServiceNow. Nothing CloudVision offers may accept one.
SOURCE_FIELDS = (
    "name",
    "number",
    "short_description",
    "operational_status",
    "assignment_group",
    "sys_id",
    "sys_updated_on",
)


def routes(app: FastAPI) -> dict[str, set[str]]:
    schema = app.openapi()
    return {
        path: {method.upper() for method in operations}
        for path, operations in schema["paths"].items()
        if path.startswith("/api/knowledge/")
    }


class TestTheCatalogueHasNoWriter:
    def test_the_service_collection_is_read_only(self, app: FastAPI) -> None:
        """There is no create-service endpoint, and that is the point.

        One would be the first step towards a second catalogue beside the
        authoritative one, and then "which services does this company run" has
        two answers that drift apart.
        """
        assert routes(app)["/api/knowledge/services"] == {"GET"}

    def test_a_single_service_is_read_only(self, app: FastAPI) -> None:
        assert routes(app)["/api/knowledge/services/{service_id}"] == {"GET"}

    def test_no_verb_reaches_a_catalogue_path(self, app: FastAPI) -> None:
        """The two catalogue paths themselves take nothing but GET.

        Writes *under* a service are fine and expected - a knowledge profile
        and a dependency edge are both CloudVision's - so this names the two
        catalogue paths exactly rather than matching on a suffix, which would
        also catch `/systems/{id}/services` and say the wrong thing about it.
        """
        catalogue = {"/api/knowledge/services", "/api/knowledge/services/{service_id}"}

        for path, methods in routes(app).items():
            if path in catalogue:
                assert not (methods & WRITE_METHODS), f"{path} accepts {methods & WRITE_METHODS}"


class TestTheLibraryHasNoWriter:
    def test_documents_are_read_only(self, app: FastAPI) -> None:
        """An editor here would turn general knowledge into company truth.

        Somebody corrects a reference page to match how this company runs the
        technology; the row still says `general_knowledge`; and the assistant's
        precedence rule is left resting on a distinction that stopped being
        true. New material arrives by importing a pack.
        """
        assert routes(app)["/api/knowledge/documents"] == {"GET"}
        assert routes(app)["/api/knowledge/documents/{document_id}"] == {"GET"}


class TestTheEditableSurface:
    def test_customers_and_systems_are_fully_editable(self, app: FastAPI) -> None:
        table = routes(app)
        assert table["/api/knowledge/customers"] == {"GET", "POST"}
        assert table["/api/knowledge/customers/{customer_id}"] == {"GET", "PATCH", "DELETE"}
        assert table["/api/knowledge/systems"] == {"GET", "POST"}
        assert table["/api/knowledge/systems/{system_id}"] == {"GET", "PATCH", "DELETE"}

    def test_every_write_path_names_a_cloudvision_owned_thing(self, app: FastAPI) -> None:
        """Read as a list, this is the source boundary.

        The two `whatsapp/*` entries are the only ones here that are not
        CloudVision-owned *records*, and they are listed deliberately rather
        than excused. What they accept is an export file exactly as WhatsApp
        produced it, parsed with the same parser the scheduler uses; together
        they are the act of putting `_chat.txt` in `input-export/` performed
        from the browser, and they are the only way WhatsApp data enters the
        system at all.

        `validate` stages and inspects a candidate and changes nothing;
        `import` is the confirmation that actually applies it. The split is the
        explicit confirmation step an independent review required - the single
        endpoint imported on selection - and it puts a *second* POST on this
        list without widening what can be authored.

        What would breach the boundary is a path that let somebody *author* a
        source fact - a message body, a sender, a ServiceNow field. Neither can:
        they take bytes, and every message stored came out of the parser. There
        is no request model with a writable field on either.
        """
        writable = sorted(path for path, methods in routes(app).items() if methods & WRITE_METHODS)

        assert writable == [
            "/api/knowledge/customers",
            "/api/knowledge/customers/{customer_id}",
            "/api/knowledge/services/{service_id}/dependencies",
            "/api/knowledge/services/{service_id}/dependencies/{required_service_id}",
            "/api/knowledge/services/{service_id}/knowledge",
            "/api/knowledge/systems",
            "/api/knowledge/systems/{system_id}",
            "/api/knowledge/systems/{system_id}/services",
            "/api/knowledge/systems/{system_id}/services/{service_id}",
            "/api/knowledge/whatsapp/import",
            "/api/knowledge/whatsapp/validate",
        ]

    def test_the_export_upload_accepts_no_authored_field(self, app: FastAPI) -> None:
        """The boundary the entries above rest on, asserted rather than promised.

        A request body schema here would mean somebody could type a message, a
        sender or a timestamp. Both endpoints take the export's raw bytes, so
        neither declares a JSON body - and if one is ever added, this fails.

        `import` carries exactly one parameter, and it is a *confirmation
        token*: the digest of the candidate the operator was shown. It names
        which staged bytes to apply, never where to write them - the
        destination is still computed from configuration and never supplied.
        """
        paths = app.openapi()["paths"]

        validate = paths["/api/knowledge/whatsapp/validate"]["post"]
        assert "requestBody" not in validate
        assert validate.get("parameters", []) == []

        confirm = paths["/api/knowledge/whatsapp/import"]["post"]
        assert "requestBody" not in confirm
        assert [p["name"] for p in confirm.get("parameters", [])] == ["token"]
        assert all(p["in"] == "query" for p in confirm.get("parameters", []))


class TestRequestModelsCannotCarrySourceFacts:
    @pytest.mark.parametrize("field", SOURCE_FIELDS)
    def test_a_service_link_accepts_only_an_identity(self, field: str) -> None:
        """A name in this payload would be a service somebody typed."""
        assert field not in ServiceLinkWrite.model_fields

    @pytest.mark.parametrize("field", SOURCE_FIELDS)
    def test_a_knowledge_profile_accepts_no_source_column(self, field: str) -> None:
        assert field not in ServiceKnowledgeWrite.model_fields

    def test_the_knowledge_profile_keeps_its_fields_separate(self) -> None:
        """Not one blob. Each field answers a different question."""
        assert set(ServiceKnowledgeWrite.model_fields) == {
            "purpose",
            "internal_description",
            "customer_usage",
            "common_use_cases",
            "operational_notes",
            "architecture_notes",
            "support_context",
            "source_note",
        }

    def test_written_text_is_bounded(self) -> None:
        """An unbounded body on a write endpoint is a way to fill a disk."""
        oversized = {"purpose": "x" * 20_001}

        with pytest.raises(ValueError):
            ServiceKnowledgeWrite(**oversized)


class TestResponsesLabelWhatIsEditable:
    def test_a_service_says_where_it_came_from(self) -> None:
        """So a client renders the boundary without hard-coding today's field list."""
        summary = ServiceSummary(sys_id="a" * 32)

        assert summary.source == "servicenow"
        assert summary.editable is False

    def test_a_reference_document_says_it_is_general_knowledge(self) -> None:
        summary = KnowledgeDocumentSummary(
            id=1, canonical_key="k", version=1, title="t", state="current"
        )

        assert summary.knowledge_type == "general_knowledge"
        assert summary.editable is False


class TestNoResponseCanCarryASecret:
    @pytest.mark.parametrize(
        "model", [ServiceSummary, KnowledgeDocumentSummary], ids=lambda m: m.__name__
    )
    def test_there_is_no_free_form_passthrough(self, model: type) -> None:
        """A free-form field is how a credential eventually reaches a response.

        It gets added for one harmless value and filled from something else two
        phases later. These models have nowhere to put one.
        """
        for name in ("extra", "metadata", "config", "detail", "raw"):
            assert name not in model.model_fields

    @pytest.mark.parametrize(
        "forbidden", ["url", "password", "token", "secret", "authorization", "credential"]
    )
    def test_no_field_is_named_after_a_credential(self, forbidden: str) -> None:
        for model in (ServiceSummary, KnowledgeDocumentSummary):
            assert not any(forbidden in name.lower() for name in model.model_fields)
