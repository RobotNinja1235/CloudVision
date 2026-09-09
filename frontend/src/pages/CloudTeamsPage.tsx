import { KnowledgeManagement } from "@/features/knowledge/KnowledgeManagement";

/**
 * The Cloud Teams page.
 *
 * Until now this was a placeholder for Phase 21. Phase 15.5 gives it its first
 * real content - knowledge management - which belongs here rather than in a
 * navigation item of its own: customers, systems and service knowledge are
 * what the cloud teams maintain, and a second top-level entry would put the
 * team's own data somewhere other than the team's own page.
 *
 * The notice above the section is deliberate. Team and organisation management
 * - people, roles, rosters - is still Phase 21 and is not built. Saying so is
 * the honest reading of a page whose title promises more than it currently
 * holds; letting a visitor conclude from a working section that the rest works
 * too would be the dishonest one.
 */
export function CloudTeamsPage() {
  return (
    <main className="page-frame" aria-labelledby="teams-title">
      <div className="page-head">
        <h1 id="teams-title" className="page-frame__title">
          <span className="page-head__mark" aria-hidden="true">
            👥
          </span>
          לצוותי הענן
        </h1>
      </div>
      <p className="page-frame__note">
        ניהול הצוותים עצמם — אנשים, תפקידים ושיוך ארגוני — ייבנה בשלב 21 ואינו זמין עדיין.
        החלק שכן פעיל הוא ניהול הידע שלמטה.
      </p>

      <KnowledgeManagement />
    </main>
  );
}
