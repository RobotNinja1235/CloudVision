"""What a question about a technology is about, decided from names and not from similarity.

``classify`` takes the registry as an argument, so nothing here needs a database: the registry is
built by hand from the kind of entries an imported pack produces. The cases are the ones that went
wrong when the library grew from a handful of articles to a real one - a term answered with the
headline of its article, a second clause mistaken for a question about the company, a product the
library has never heard of answered with the nearest article about something else.
"""

from __future__ import annotations

import pytest

from app.services.assistant import technical_questions
from app.services.assistant.knowledge_registry import KnowledgeEntry, KnowledgeRegistry
from app.services.assistant.technical_questions import Kind, classify, direct_company_subject


def entry(
    key: str,
    technology: str,
    *,
    role: str = "detail",
    aliases: tuple[str, ...] = (),
    technology_aliases: tuple[str, ...] = (),
    definition_aliases: tuple[str, ...] = (),
) -> KnowledgeEntry:
    return KnowledgeEntry(
        key=key,
        title=technology if role == "overview" else f"{technology}: {key}",
        technology=technology,
        aliases=aliases,
        role=role,
        technology_aliases=technology_aliases,
        definition_aliases=definition_aliases,
    )


REGISTRY = KnowledgeRegistry(
    entries=(
        entry("redis/overview", "Redis", role="overview", technology_aliases=("רדיס",)),
        entry("redis/persistence", "Redis", aliases=("RDB", "AOF")),
        entry("redis/ha", "Redis", aliases=("hash slot", "Sentinel")),
        entry(
            "postgresql/overview",
            "PostgreSQL",
            role="overview",
            technology_aliases=("Postgres",),
            aliases=("VACUUM", "WAL"),
        ),
        entry("sso/overview", "SSO", role="overview"),
        entry(
            "monitoring/overview",
            "Monitoring",
            role="overview",
            aliases=("SLI", "SLO", "SLA"),
        ),
        entry(
            "cv/terms",
            "CloudVision Terminology",
            role="overview",
            definition_aliases=("פעילות", "טיקט"),
        ),
    )
)


def ask(question: str, *, operational: bool = False, inherited: str = "", allow_open: bool = False):
    return classify(
        None,  # type: ignore[arg-type]  - the registry is given, so no session is needed
        question,
        inherited_subject=inherited,
        operational=operational,
        registry=REGISTRY,
        allow_open=allow_open,
    )


PLATFORMS = KnowledgeRegistry(
    entries=(
        entry("kubernetes/overview", "Kubernetes", role="overview", technology_aliases=("K8s",)),
        entry("kubernetes/networking", "Kubernetes", aliases=("ClusterIP", "Service ב-Kubernetes")),
        entry("mesh/overview", "Service Mesh", role="overview", aliases=("Istio",)),
        entry("redis/overview", "Redis", role="overview"),
    )
)


def ask_platforms(question: str):
    return classify(
        None,  # type: ignore[arg-type]
        question,
        operational=False,
        registry=PLATFORMS,
    )


class TestAWordThatUsuallyMeansTheCompanysService:
    """ "Service" opens "מה זה Service Redis?" - the catalogue - and also the name of a Kubernetes
    object and of a whole technology. Which one it is depends on whether the library knows the
    name it begins, not on the word."""

    def test_a_term_of_a_technology_is_explained_from_the_article_that_holds_it(self) -> None:
        for question in (
            "מה זה Service ב-Kubernetes?",
            "מה זה Service ב-Kubernetes ומה הסוגים שלו?",
        ):
            result = ask_platforms(question)
            assert result is not None, question
            assert not result.service_framed, question
            assert not result.company_part, question
            assert result.keys == ("kubernetes/networking",), question
            assert result.kind is Kind.EXPLANATION, question

    def test_a_technology_whose_name_begins_with_it_is_defined_by_its_overview(self) -> None:
        result = ask_platforms("מה זה Service Mesh?")
        assert result is not None
        assert not result.service_framed and not result.company_part
        assert result.primary_key == "mesh/overview"

    def test_the_company_service_of_that_name_is_still_the_company_service(self) -> None:
        for question in ("מה זה Service Redis?", "מה זה שירות Redis?"):
            result = ask_platforms(question)
            assert result is not None, question
            assert result.service_framed and result.company_part, question
            assert result.primary_key == "redis/overview", question


class TestDefinitions:
    def test_a_bare_technology_is_defined_by_its_overview(self) -> None:
        result = ask("מה זה Redis?")
        assert result is not None
        assert result.kind is Kind.DEFINITION
        assert result.primary_key == "redis/overview"
        assert not result.company_part

    def test_a_hebrew_spelling_is_the_same_technology(self) -> None:
        result = ask("מה זה רדיס?")
        assert (
            result is not None
            and result.subject == "Redis"
            and result.primary_key == "redis/overview"
        )

    def test_saying_service_asks_about_the_company_too(self) -> None:
        result = ask("מהו שירות Redis?")
        assert result is not None
        assert result.service_framed and result.company_part
        assert result.primary_key == "redis/overview"

    def test_a_term_is_explained_and_never_answered_by_its_articles_headline(self) -> None:
        for question in ("מה זה VACUUM ב-PostgreSQL?", "מה זה WAL?", "מה זה RDB?"):
            result = ask(question)
            assert result is not None, question
            assert result.kind is Kind.EXPLANATION, question
            assert result.primary_key == "", question

    def test_several_terms_of_one_article_are_one_explanation_of_that_article(self) -> None:
        result = ask("מה זה SLI, SLO ו-SLA?")
        assert result is not None
        assert result.kind is Kind.EXPLANATION
        assert result.keys == ("monitoring/overview",)

    def test_a_product_word_of_cloudvision_is_defined_by_the_glossary(self) -> None:
        result = ask("מה זה פעילות?")
        assert result is not None
        assert result.kind is Kind.DEFINITION
        assert result.primary_key == "cv/terms"
        assert result.keys == ("cv/terms",)

    def test_that_word_is_a_name_only_as_the_whole_subject_of_a_definition(self) -> None:
        assert ask("כמה פעילויות היו השבוע?", operational=True) is None
        assert ask("מי ביצע את הפעילות האחרונה של צוות Data?") is None


class TestExplanations:
    def test_a_deeper_question_about_a_known_technology_is_an_explanation(self) -> None:
        result = ask("איך Redis מחליט אילו מפתחות למחוק?")
        assert result is not None
        assert result.kind is Kind.EXPLANATION
        assert set(result.keys) == {"redis/overview", "redis/persistence", "redis/ha"}

    def test_a_term_and_a_technology_together_search_both(self) -> None:
        result = ask("מה ההבדל בין RDB ל-AOF ב-Redis?")
        assert result is not None
        assert set(result.keys) >= {"redis/persistence", "redis/overview"}

    def test_a_plural_term_is_the_term(self) -> None:
        result = ask("כמה hash slots יש ב-Redis Cluster ולמה זה חשוב?")
        assert result is not None
        assert "redis/ha" in result.keys


class TestTheCompanyClause:
    def test_a_clause_about_us_is_the_companys_and_is_cut_off(self) -> None:
        result = ask("מה זה Redis ואיך אנחנו משתמשים בו?")
        assert result is not None
        assert result.company_part
        assert result.company_clause.startswith("ואיך אנחנו")
        assert "אנחנו" not in result.focus

    def test_a_second_question_about_the_technology_is_not_a_question_about_us(self) -> None:
        result = ask("כמה hash slots יש ב-Redis Cluster ולמה זה חשוב?")
        assert result is not None
        assert not result.company_part
        assert result.company_clause == ""

    def test_a_clause_that_asks_for_records_is_kept_to_be_answered_by_sql(self) -> None:
        result = ask("מה זה SSO ואילו פעילויות היו עבורו בחודש האחרון?")
        assert result is not None
        assert result.company_part
        assert result.operational_clause.startswith("ואילו פעילויות")

    def test_a_clause_about_ownership_is_not_a_clause_about_records(self) -> None:
        result = ask("מה זה Kafka ומי אחראי עליו אצלנו?") or ask(
            "מה זה Redis ומי אחראי עליו אצלנו?"
        )
        assert result is not None
        assert result.company_part and result.operational_clause == ""


class TestWhatIsNotTechnical:
    def test_a_measure_of_the_companys_records_is_not_an_unknown_product(self) -> None:
        assert ask("what is the average duration?", operational=True) is None
        assert ask("מה הממוצע של משך הביצוע?", operational=True) is None

    def test_a_request_for_records_that_opens_like_a_definition_is_not_technical(self) -> None:
        assert ask("ספר לי על טיקטים בשירות Redis", operational=True) is None

    def test_an_everyday_technical_word_is_not_a_product_nobody_has_heard_of(self) -> None:
        assert ask("מה זה snapshot?") is None
        assert ask("מה זה cluster?") is None


class TestOpenConcepts:
    """A conceptual question that names nothing the library holds is still a question for it.

    "למה הגדלת max_connections לא תמיד פותרת את הבעיה?" names a parameter and no product, so
    no article is named - and the nearest ServiceNow record is no answer either. It is asked of
    the library by meaning, and only when the planner allows it.
    """

    QUESTION = "למה הגדלת max_connections במסד נתונים לא תמיד פותרת את הבעיה?"

    def test_a_why_question_with_no_known_name_is_an_open_concept(self) -> None:
        result = ask(self.QUESTION, allow_open=True)
        assert result is not None
        assert result.open_concept
        assert result.kind is Kind.EXPLANATION
        assert result.subject == "" and result.keys == () and result.unknown == ()
        assert result.focus == self.QUESTION

    def test_it_is_not_one_unless_the_planner_allows_it(self) -> None:
        assert ask(self.QUESTION) is None

    @pytest.mark.parametrize(
        "question",
        [
            "איך עובד load balancing?",
            "מה ההבדל בין latency ל-throughput?",
            "מתי כדאי להשתמש ב-connection pooling?",
            "מדוע גיבוי אינו מחליף שכפול?",
        ],
    )
    def test_the_frames_of_an_explanation_are_recognised(self, question: str) -> None:
        result = ask(question, allow_open=True)
        assert result is not None and result.open_concept, question

    def test_an_everyday_technical_word_is_asked_of_the_library_when_allowed(self) -> None:
        result = ask("מה זה snapshot?", allow_open=True)
        assert result is not None and result.open_concept
        assert ask("מה זה snapshot?") is None

    @pytest.mark.parametrize(
        "question",
        ["מה זה max_connections?", "הסבר את innodb_buffer_pool_size", "מהו vm.swappiness?"],
    )
    def test_a_setting_is_not_a_product_the_library_lacks(self, question: str) -> None:
        """ "max_connections" is spelled like a parameter, so "no document about a product called
        max_connections" would be a claim about something nobody named."""
        result = ask(question, allow_open=True)
        assert result is not None and result.open_concept and result.unknown == (), question

    def test_a_hebrew_word_the_library_does_not_list_is_a_concept_not_an_unknown_product(
        self,
    ) -> None:
        """ "No verified document about a product called …" is false of a concept an article
        explains in passing; if nothing says anything about the word, the open route says so."""
        result = ask("מה זה אחידות בסופו של דבר?", allow_open=True)
        assert result is not None and result.open_concept and result.unknown == ()
        assert ask("מה זה אחידות בסופו של דבר?") is None

    def test_a_known_technology_is_never_an_open_concept(self) -> None:
        result = ask("למה Redis מהיר?", allow_open=True)
        assert result is not None
        assert not result.open_concept and result.subject == "Redis"

    def test_a_product_nobody_has_heard_of_is_reported_and_not_searched_for(self) -> None:
        result = ask("למה Zorblax איטי?", allow_open=True)
        assert result is not None
        assert not result.open_concept
        assert result.unknown == ("Zorblax",)

    @pytest.mark.parametrize(
        "question",
        [
            "למה פעילויות מתוכננות נכשלות?",
            "למה כמה פעילויות נפתחו בספטמבר?",
            "למה הטיקט נשאר פתוח?",
            "max_connections גבוה",
        ],
    )
    def test_a_question_about_the_companys_records_or_without_an_explanatory_frame_is_not(
        self, question: str
    ) -> None:
        assert ask(question, allow_open=True) is None, question

    def test_a_question_that_also_asks_about_us_is_left_to_the_company_path(self) -> None:
        assert ask("למה משתמשים במטמון ואיך אנחנו משתמשים בו?", allow_open=True) is None

    def test_a_request_for_records_is_not_a_question_for_the_library(self) -> None:
        assert (
            ask("למה הגדלת max_connections ב-5 הימים האחרונים?", operational=True, allow_open=True)
            is None
        )


class TestUnknownProducts:
    def test_a_product_the_library_never_heard_of_is_reported_not_substituted(self) -> None:
        result = ask("מה זה Memcached?")
        assert result is not None
        assert result.unknown == ("Memcached",)
        assert result.keys == ()

    def test_a_slip_of_the_keyboard_is_offered_as_a_question(self) -> None:
        result = ask("מה זה Reddis?")
        assert result is not None
        assert result.keys == ()
        assert result.suggestions == ("Redis",)

    def test_a_different_product_is_not_a_suggestion(self) -> None:
        result = ask("מה זה Valkey?")
        assert result is not None and result.suggestions == ()

    def test_an_unknown_product_beside_a_known_one_is_still_reported(self) -> None:
        result = ask("מה ההבדל בין Redis ל-Memcached?")
        assert result is not None
        assert "Memcached" in result.unknown
        assert result.technologies == ("Redis",)


class TestOwnershipQuestions:
    @pytest.mark.parametrize(
        ("question", "subject"),
        [
            ("מי הצוות האחראי על Redis?", "Redis"),
            ("מי הצוות האחראי על שירות Redis ומה הבעיות בו?", "Redis"),
            ("איזה צוות אחראי על SSO?", "SSO"),
            ("של איזה צוות שירות Container Registry?", "Container Registry"),
            ("האם יש אצלנו שירות Kafka?", "Kafka"),
            ("איך אנחנו משתמשים ב-PostgreSQL?", "PostgreSQL"),
        ],
    )
    def test_the_subject_ends_where_a_second_question_begins(
        self, question: str, subject: str
    ) -> None:
        assert direct_company_subject(question) == subject

    def test_a_question_about_the_technology_has_no_company_subject(self) -> None:
        assert direct_company_subject("מה זה Redis?") == ""

    def test_the_curated_answer_helper_is_importable(self) -> None:
        assert callable(technical_questions.curated_short_answer)


class TestTheSecondQuestionOfACompanyQuestion:
    """ "מי הצוות האחראי על Kafka ומה הבעיות בו?" asks two things, and answered one."""

    @pytest.mark.parametrize(
        ("question", "clause"),
        [
            ("מי הצוות האחראי על שירות Redis ומה הבעיות בו?", "ואילו בעיות בו?"),
            ("מי הצוות האחראי על Redis ואילו טיקטים פתוחים יש לו?", "ואילו טיקטים פתוחים יש לו?"),
            ("איזה צוות אחראי על SSO, ומה הפעילויות שלו?", "ואילו פעילויות שלו?"),
        ],
    )
    def test_the_clause_that_asks_for_records_is_kept_as_a_listing(
        self, question: str, clause: str
    ) -> None:
        assert technical_questions.operational_clause_of(question) == clause

    @pytest.mark.parametrize(
        "question",
        [
            "מי הצוות האחראי על Redis?",
            "מה זה Redis ואיך אנחנו משתמשים בו?",
            "מי הצוות האחראי על Redis ומי מנהל אותו?",
        ],
    )
    def test_a_second_question_that_is_not_about_records_is_not_one(self, question: str) -> None:
        assert technical_questions.operational_clause_of(question) == ""
