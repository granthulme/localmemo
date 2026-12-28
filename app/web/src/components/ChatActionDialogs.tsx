import * as React from "react";
import { toast } from "sonner";
import type { ChatRef } from "@/components/ChatRow";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Field, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { chatTitle, displayChatTitle, MAX_TITLE_CHARS } from "@/lib/memoLibrary";

const message = (e: unknown, fallback: string) => (e instanceof Error && e.message ? e.message : fallback);

export function RenameChatDialog({
  chat,
  onClose,
  onRename,
}: {
  chat: ChatRef | null;
  onClose: () => void;
  /** An empty title goes back to the one made from the question. */
  onRename: (chat: ChatRef, title: string) => Promise<unknown>;
}) {
  const [title, setTitle] = React.useState("");
  const [saving, setSaving] = React.useState(false);
  React.useEffect(() => {
    if (chat) setTitle(chat.title ?? "");
  }, [chat]);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!chat || saving) return;
    setSaving(true);
    try {
      if (title.trim() !== (chat.title ?? "")) await onRename(chat, title.trim());
      onClose();
    } catch (err) {
      toast.error(message(err, "Could not rename the chat."));
    } finally {
      setSaving(false);
    }
  };
  return (
    <Dialog open={chat !== null} onOpenChange={(open) => !open && !saving && onClose()}>
      <DialogContent className="sm:max-w-sm">
        <form onSubmit={submit} className="flex flex-col gap-4">
          <DialogHeader>
            <DialogTitle>Rename chat</DialogTitle>
            <DialogDescription>
              The title is used in Recents and on exported memos. Leave it empty to use the question.
            </DialogDescription>
          </DialogHeader>
          <Field>
            <FieldLabel htmlFor="rename-chat">Title</FieldLabel>
            <Input
              id="rename-chat"
              value={title}
              placeholder={chat ? chatTitle(chat.question) : undefined}
              maxLength={MAX_TITLE_CHARS}
              autoFocus
              disabled={saving}
              onChange={(e) => setTitle(e.target.value)}
            />
          </Field>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={onClose} disabled={saving}>
              Cancel
            </Button>
            <Button type="submit" disabled={saving}>
              Rename
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function DeleteChatDialog({
  chat,
  onClose,
  onDelete,
}: {
  chat: ChatRef | null;
  onClose: () => void;
  onDelete: (chat: ChatRef) => Promise<void>;
}) {
  const [deleting, setDeleting] = React.useState(false);
  const remove = async () => {
    if (!chat) return;
    setDeleting(true);
    try {
      await onDelete(chat);
      onClose();
    } catch (err) {
      toast.error(message(err, "Could not delete the chat."));
    } finally {
      setDeleting(false);
    }
  };
  return (
    <Dialog open={chat !== null} onOpenChange={(open) => !open && !deleting && onClose()}>
      <DialogContent className="sm:max-w-sm">
        <DialogHeader>
          <DialogTitle>Delete this chat?</DialogTitle>
          <DialogDescription className="wrap-anywhere">
            &ldquo;{chat ? displayChatTitle(chat) : ""}&rdquo;: its saved memo and follow-ups will be removed from this
            machine. The client matter or law it was asked about, and its files, are not deleted. This cannot be
            undone.
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button type="button" variant="ghost" onClick={onClose} disabled={deleting}>
            Cancel
          </Button>
          <Button type="button" variant="destructive" onClick={() => void remove()} disabled={deleting}>
            Delete chat
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
