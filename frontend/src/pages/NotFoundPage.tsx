import { Link } from "react-router-dom";

export function NotFoundPage() {
  return (
    <main className="page">
      <h1 className="page__title">Page not found</h1>
      <p className="page__subtitle">The requested page does not exist.</p>
      <Link to="/">Back to CloudVision</Link>
    </main>
  );
}
