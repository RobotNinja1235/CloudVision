import { useClusters } from "@/api/dashboards";

/**
 * The cluster field of the Requests header: every cluster, or one of the clusters the requests carry
 * (the request's catalogue variable `cluster`).
 *
 * A plain select in the shared filter card, built like the team field (its own icon), so the fields
 * read as one control. Its choices are the names the server lists - each with how many requests carry
 * it - and a name the address holds that the list does not (a link made before a cluster went, a typo)
 * is still offered, marked as not in the list, so the page never hides what it is narrowed by.
 */
export function ClusterFilter({
  id,
  value,
  onChange,
}: {
  /** Unique on the page, because the label points at it. */
  id: string;
  value: string | null;
  onChange: (cluster: string | null) => void;
}) {
  const clusters = useClusters();
  const options = clusters.data?.clusters ?? [];
  const known = value === null || options.some((option) => option.value === value);

  return (
    <div className="stats-filters__field ops-cluster">
      <label className="stats-filters__label" htmlFor={id}>
        קלאסטר
      </label>
      <select
        id={id}
        className="stats-filters__select stats-filters__select--cluster"
        value={value ?? ""}
        onChange={(event) => onChange(event.target.value === "" ? null : event.target.value)}
      >
        <option value="">כל הקלאסטרים</option>
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
        {known || value === null ? null : <option value={value}>{`${value} (לא ברשימה)`}</option>}
      </select>
    </div>
  );
}
