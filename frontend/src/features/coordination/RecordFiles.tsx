import { useId, useState } from "react";

import { attachmentUrl } from "@/api/coordination";
import type { AttachmentFile, AttachmentGroup, RecordAttachments } from "@/types/coordination";

import { formatBytes, formatInstant } from "./text";
import { TechName } from "./Value";

/**
 * A record's files: the file columns of the Change form ("previous
 * investigations" and any like it) and the files added to the record itself.
 *
 * The page lists them by name, size and uploader; the bytes come from this server
 * when somebody opens one - never from ServiceNow directly, which the browser has no
 * credentials for. A picture is shown as a small preview and opens in place; every
 * other file is a download. Every link opens in a tab of its own, so a file the
 * server refuses (too large, denied, ServiceNow down) shows its error there and the
 * record the meeting is reading is never replaced by it. A column nothing was
 * uploaded to is listed and says so: that is a statement, not an absence.
 */

const UNAVAILABLE: Record<Exclude<RecordAttachments["state"], "loaded">, string> = {
  not_configured: "חיבור ל-ServiceNow לא הוגדר",
  forbidden: "אין הרשאה להצגת הקבצים",
  error: "לא ניתן לטעון כעת את הקבצים",
};

function FileIcon() {
  return (
    <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" focusable="false">
      <path
        d="M7 3h7l5 5v12a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z M14 3v5h5"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function DownloadIcon() {
  return (
    <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" focusable="false">
      <path
        d="M12 4v11m0 0l-4-4m4 4l4-4M5 19h14"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** A picture's preview, which gives way to the generic icon if it cannot be loaded. */
function Preview({ file }: { file: AttachmentFile }) {
  const [broken, setBroken] = useState(false);
  if (broken) {
    return (
      <span className="coord-file__icon">
        <FileIcon />
      </span>
    );
  }
  return (
    <img
      className="coord-file__image"
      src={attachmentUrl(file.sys_id, { inline: true })}
      alt={file.file_name}
      loading="lazy"
      onError={() => setBroken(true)}
    />
  );
}

function FileItem({ file, timeZone }: { file: AttachmentFile; timeZone: string }) {
  const details = [
    file.size_bytes === null ? null : formatBytes(file.size_bytes),
    file.created_by,
    formatInstant(file.created_at, timeZone),
  ].filter((part): part is string => Boolean(part));

  return (
    <li className="coord-file">
      {file.is_image ? (
        <a
          className="coord-file__preview"
          href={attachmentUrl(file.sys_id, { inline: true })}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={`פתיחת התמונה ${file.file_name}`}
        >
          <Preview file={file} />
        </a>
      ) : (
        <span className="coord-file__icon">
          <FileIcon />
        </span>
      )}
      <div className="coord-file__meta">
        {file.is_image ? (
          <a
            className="coord-file__name"
            href={attachmentUrl(file.sys_id, { inline: true })}
            target="_blank"
            rel="noopener noreferrer"
            dir="auto"
          >
            {file.file_name}
          </a>
        ) : (
          <a
            className="coord-file__name"
            href={attachmentUrl(file.sys_id)}
            target="_blank"
            rel="noopener noreferrer"
            download
            dir="auto"
          >
            {file.file_name}
          </a>
        )}
        {details.length > 0 ? (
          <span className="coord-file__details" dir="auto">
            {details.join(" · ")}
          </span>
        ) : null}
      </div>
      <a
        className="coord-file__download"
        href={attachmentUrl(file.sys_id)}
        target="_blank"
        rel="noopener noreferrer"
        download
        aria-label={`הורדת ${file.file_name}`}
        title="הורדה"
      >
        <DownloadIcon />
      </a>
    </li>
  );
}

function Group({
  group,
  timeZone,
  showNames,
}: {
  group: AttachmentGroup;
  timeZone: string;
  showNames: boolean;
}) {
  return (
    <div className="coord-files__group" data-field={group.field ?? "attachments"}>
      <h4 className="coord-files__label">
        <span dir="auto">{group.label}</span>
        {showNames && group.field ? <TechName name={group.field} /> : null}
      </h4>
      {group.files.length === 0 ? (
        <p className="coord-files__empty">לא הועלה קובץ</p>
      ) : (
        <ul className="coord-files__list">
          {group.files.map((file) => (
            <FileItem key={file.sys_id} file={file} timeZone={timeZone} />
          ))}
        </ul>
      )}
    </div>
  );
}

export function RecordFiles({
  attachments,
  timeZone,
  showNames,
  onRetry,
}: {
  attachments: RecordAttachments;
  timeZone: string;
  showNames: boolean;
  onRetry: () => void;
}) {
  const titleId = useId();
  let body: React.ReactNode;
  if (attachments.state !== "loaded") {
    body = (
      <div
        className={`coord-related__state coord-related__state--${attachments.state}`}
        role={attachments.state === "error" ? "alert" : undefined}
      >
        <span>{UNAVAILABLE[attachments.state]}</span>
        {attachments.state === "error" ? (
          <button type="button" className="coord-link-button" onClick={onRetry}>
            נסה שוב
          </button>
        ) : null}
      </div>
    );
  } else if (attachments.groups.length === 0) {
    body = <p className="coord-related__state">אין קבצים מצורפים לפעילות</p>;
  } else {
    body = (
      <div className="coord-files__groups">
        {attachments.groups.map((group) => (
          <Group
            key={group.field ?? "attachments"}
            group={group}
            timeZone={timeZone}
            showNames={showNames}
          />
        ))}
      </div>
    );
  }

  const count = attachments.groups.reduce((sum, group) => sum + group.files.length, 0);
  return (
    <section className="coord-related coord-related--full coord-files" aria-labelledby={titleId}>
      <h3 className="coord-files__head" id={titleId}>
        <span className="coord-related__label">קבצים</span>
        {attachments.state === "loaded" && count > 0 ? (
          <span className="coord-related__count">{`${count} ${count === 1 ? "קובץ" : "קבצים"}`}</span>
        ) : null}
      </h3>
      <div className="coord-files__body">{body}</div>
    </section>
  );
}
