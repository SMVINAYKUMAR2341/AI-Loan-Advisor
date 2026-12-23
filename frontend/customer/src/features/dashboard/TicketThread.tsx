import { useEffect, useState } from "react";

type Thread = {
    messages: {id: string; sender_type: string; message: string; created_at: string; has_attachment: boolean}[];
    has_more: boolean;
    resolution_summary?: string;
    status: string;
};

export function TicketThread({ticket, refresh, authFetch}: {
    ticket: {id: string; status: string};
    refresh: () => void;
    authFetch: (path: string, init?: RequestInit) => Promise<Response>;
}) {
    const path = "/tickets/" + ticket.id;
    const [open, setOpen] = useState(false);
    const [offset, setOffset] = useState(0);
    const [thread, setThread] = useState<Thread>();
    const [draft, setDraft] = useState("");
    const [file, setFile] = useState<File>();
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const [revision, setRevision] = useState(0);
    useEffect(() => {
        if (!open) return;
        const controller = new AbortController();
        setThread(undefined);
        setFile(undefined);
        setError("");
        authFetch(path + "?offset=" + offset, {signal: controller.signal})
            .then(async response => {
                if (!response.ok) throw new Error();
                const data = await response.json();
                if (!controller.signal.aborted) setThread(data);
            }).catch(() => {
                if (!controller.signal.aborted) setError("Could not load conversation. Close and reopen to retry.");
            });
        return () => controller.abort();
    }, [open, offset, path, authFetch, revision, ticket.status]);

    async function download(id: string) {
        try {
            const res = await authFetch(path + "/attachments/" + id);
            if (!res.ok) throw new Error();
            const link = document.createElement("a");
            link.href = URL.createObjectURL(await res.blob());
            link.download = "support.txt";
            link.click();
            setTimeout(() => URL.revokeObjectURL(link.href), 1000);
        } catch { setError("Could not download attachment."); }
    }

    async function send() {
        if (busy || !draft.trim()) return;
        if (file && (file.size > 32768 || !file.name.toLowerCase().endsWith(".txt"))) {
            setError("Choose a text file up to 32 KB.");
            return;
        }
        setBusy(true);
        try {
            const res = await authFetch(path + "/messages", {
                method: "POST", body: JSON.stringify({message: draft.trim(), attachment_text: await file?.text()})
            });
            if (!res.ok) throw new Error();
            setDraft("");
            setFile(undefined);
            setOffset(0);
            setRevision(n => n+1);
            refresh();
        } catch { setError("Delivery unconfirmed. Check the conversation before retrying."); }
        finally { setBusy(false); }
    }

    return <details className="mt-4 pt-4 border-t border-gray-700" onToggle={e => setOpen(e.currentTarget.open)}>
        <summary className="text-sm text-teal-300 cursor-pointer">View conversation</summary>
        {error && <p role="alert">{error}</p>}
        {thread && <>
            {thread.resolution_summary && <p>Resolution · {thread.resolution_summary}</p>}
            {thread.has_more && <button className="mr-4" onClick={() => setOffset(offset+50)}>Older</button>}
            {offset > 0 && <button onClick={() => setOffset(offset-50)}>Newer</button>}
            {thread.messages.map(m => <div key={m.id} className="mt-4 text-sm">
                <p className="text-gray-400">{m.sender_type === "ADMIN" ? "Support" : "You"} · {new Date(m.created_at).toLocaleString()}</p>
                <p className="whitespace-pre-wrap break-words text-white">{m.message}</p>
                {m.has_attachment && <button onClick={() => download(m.id)}>Download support.txt</button>}
            </div>)}
            {thread.status !== "CLOSED" && <>
                <textarea aria-label="Reply to support" maxLength={8000} placeholder="Write a reply" disabled={busy} value={draft}
                    onChange={e => setDraft(e.target.value)} className="w-full mt-4 rounded bg-gray-900 p-3 text-white" />
                <input type="file" accept=".txt" aria-label="Attach text" disabled={busy} onChange={e => setFile(e.target.files?.[0])}/>
                <button type="button" disabled={busy || !draft.trim()} onClick={send}
                    className="mt-2 rounded bg-teal-400 px-4 py-2 text-gray-950 disabled:opacity-50">
                    {busy ? "Sending…" : thread.status === "RESOLVED" ? "Reopen and reply" : "Send reply"}
                </button>
            </>}
        </>}
    </details>;
}
