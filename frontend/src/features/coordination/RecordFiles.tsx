import { useId, useState } from "react";

import { bidiDir } from "@/components/bidi";
import { attachmentUrl } from "@/api/coordination";
import type { AttachmentFile, AttachmentGroup, RecordAttachments } from "@/types/coordination";

import { fileNote, isOpenable, versionTitle } from "./fileState";
import { PaperclipIcon } from "./recordIcons";
import { formatBytes, formatInstant } from "./text";

/**
 * A record's files: the file columns of the Change form ("previous
 * investigations" and any like it) and the files added to the record itself.
 *
 * The page lists them by name, size and uploader; the bytes come from this server,
 * which holds them in PostgreSQL - opening, previewing or downloading a file never
 * reaches ServiceNow, and there is no link to it anywhere here. A picture is shown as
 * a small preview and opens in place; every other file is a download. Every link opens
 * in a tab of its own, so a file the server refuses shows its answer there and the
 * record the meeting is reading is never replaced by it. A column nothing was
 * uploaded to is listed and says so: that is a statement, not an absence.
 *
 * What is stored locally is said, file by file, because it is not always the file's
 * current version: one whose bytes are not stored yet is *waiting*, one whose last
 * fetch failed says so, one above the supported size is never stored, and one whose
 * newer version could not be fetched is still the earlier version - named as such, with
 * the reason. Each address carries the stored version's token, so a replaced file has a
 * new address and a cached preview of the old one is never what is shown.
 */

const UNAVAILABLE: Record<Exclude<RecordAttachments["state"], "loaded">, string> = {
  not_configured: "חיבור ל-ServiceNow לא הוגדר",
  forbidden: "אין הרשאה להצגת הקבצים",
  error: "לא ניתן לטעון כעת את הקבצים",
  not_synced: "הקבצים טרם סונכרנו מ-ServiceNow",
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

/**
 * A picture's preview, which gives way to the generic icon if it cannot be loaded. It is
 * keyed by the stored version by its parent, so a replaced picture starts again instead
 * of keeping the failure - or the image - of the one before.
 */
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
      src={attachmentUrl(file.sys_id, { inline: true, version: file.version })}
      alt={file.file_name}
      loading="lazy"
      onError={() => setBroken(true)}
    />
  );
}

function FileItem({ file, timeZone }: { file: AttachmentFile; timeZone: string }) {
  const note = fileNote(file);
  const openable = isOpenable(file);
  const details = [
    file.size_bytes === null ? null : formatBytes(file.size_bytes),
    file.created_by,
    formatInstant(file.created_at, timeZone),
  ].filter((part): part is string => Boolean(part));
  const inlineHref = attachmentUrl(file.sys_id, { inline: true, version: file.version });
  const downloadHref = attachmentUrl(file.sys_id, { version: file.version });

  return (
    <li
      className="coord-file"
      data-content-state={file.content_state}
      title={versionTitle(file, timeZone)}
    >
      {openable && file.is_image ? (
        <a
          className="coord-file__preview"
          href={inlineHref}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={`פתיחת התמונה ${file.file_name}`}
        >
          <Preview key={`${file.sys_id}:${file.version}`} file={file} />
        </a>
      ) : (
        <span className="coord-file__icon">
          <FileIcon />
        </span>
      )}
      <div className="coord-file__meta">
        {!openable ? (
          <span className="coord-file__name coord-file__name--static" dir={bidiDir(file.file_name)}>
            {file.file_name}
          </span>
        ) : file.is_image ? (
          <a
            className="coord-file__name"
            href={inlineHref}
            target="_blank"
            rel="noopener noreferrer"
            dir={bidiDir(file.file_name)}
          >
            {file.file_name}
          </a>
        ) : (
          <a
            className="coord-file__name"
            href={downloadHref}
            target="_blank"
            rel="noopener noreferrer"
            download
            dir={bidiDir(file.file_name)}
          >
            {file.file_name}
          </a>
        )}
        {details.length > 0 ? (
          <span className="coord-file__details" dir={bidiDir(details.join(" · "))}>
            {details.join(" · ")}
          </span>
        ) : null}
        {note ? (
          <span
            className={`coord-file__note coord-file__note--${note.tone}`}
            role="status"
            dir={bidiDir(note.text)}
          >
            {note.text}
          </span>
        ) : null}
      </div>
      {openable ? (
        <a
          className="coord-file__download"
          href={downloadHref}
          target="_blank"
          rel="noopener noreferrer"
          download
          aria-label={`הורדת ${file.file_name}`}
          title="הורדה"
        >
          <DownloadIcon />
        </a>
      ) : null}
    </li>
  );
}

function Group({
  group,
  timeZone,
}: {
  group: AttachmentGroup;
  timeZone: string;
  showNames: boolean;
}) {
  return (
    <div className="coord-files__group" data-field={group.field ?? "attachments"}>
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

/** How many files the record has in all, in every column and loose. */
function fileCount(attachments: RecordAttachments): number {
  return attachments.groups.reduce((sum, group) => sum + group.files.length, 0);
}

/**
 * What to say about the files when there is no list to show: that there are none, or
 * why they could not be read. One short chip - a record without files does not give
 * them a row, a panel and a paragraph to say nothing.
 */
export function FilesNote({
  attachments,
  onRetry,
}: {
  attachments: RecordAttachments;
  onRetry: () => void;
}) {
  if (attachments.state === "loaded" && fileCount(attachments) > 0) return null;
  const failed = attachments.state === "error";
  return (
    <span
      className={`coord-files-note${attachments.state === "loaded" ? "" : " coord-files-note--problem"}`}
      role={failed ? "alert" : undefined}
    >
      <PaperclipIcon className="coord-files-note__icon" />
      {attachments.state === "loaded" ? "אין קבצים מצורפים" : UNAVAILABLE[attachments.state]}
      {failed ? (
        <button type="button" className="coord-link-button" onClick={onRetry}>
          נסה שוב
        </button>
      ) : null}
    </span>
  );
}

/** The files panel - only when there are files. */
export function RecordFiles({
  attachments,
  timeZone,
  showNames,
}: {
  attachments: RecordAttachments;
  timeZone: string;
  showNames: boolean;
}) {
  const titleId = useId();
  const count = fileCount(attachments);
  if (attachments.state !== "loaded" || count === 0) return null;
  return (
    <section className="coord-related coord-related--full coord-files" aria-labelledby={titleId}>
      <h3 className="coord-files__head" id={titleId}>
        <PaperclipIcon className="coord-files__head-icon" />
        <span className="coord-related__label">קבצים</span>
        <span className="coord-related__count">{`${count} ${count === 1 ? "קובץ" : "קבצים"}`}</span>
      </h3>
      <div className="coord-files__body">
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
      </div>
    </section>
  );
}
