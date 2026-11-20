/**
 * The choice to show ServiceNow's field names beside the labels of a record, as the dialogs of an
 * activity, a ticket, a request and a problem draw it: a checkbox in the dialog's footer, at the
 * left corner, on the line of the link that opens the record in ServiceNow.
 */
export function NamesToggle({
  checked,
  onChange,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <label className="coord-names-toggle coord-names-toggle--footer">
      <input
        type="checkbox"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
      />
      <span>
        {"הצג "}
        <bdi dir="ltr">field_name</bdi>
      </span>
    </label>
  );
}
