# WhatsApp export input

Place WhatsApp chat exports here.

CloudVision selects the **newest valid export**, parses it, stores canonical
messages plus one provenance occurrence per import, and only then archives or
removes superseded files. Nothing is deleted before a new export has been
parsed and committed successfully.

Exports are git-ignored: this directory keeps only `.gitkeep` and this README
under version control. Real exports contain operational and personal content
and must never be committed.

Parsing is implemented in Phase 08. Phase 03 created only the database
foundation (`whatsapp_messages`, `whatsapp_message_occurrences`).
