export type Requester = (path: string, init?: RequestInit) => Promise<Response>;

export interface Instrument {
  kind: string;
  title: string;
  status: string;
  revision: number;
  can_sign: boolean;
  terms?: string;
  role?: string;
  name?: string;
  signed_at?: string;
  digest?: string;
  sha256?: string;
  method?: string;
  history?: { revision: number; at: string; status: string; note: string; sha256: string }[];
}

export type Checklist = {
  active: boolean;
  closed: boolean;
  issued: boolean;
  otp: boolean;
  guarantee: boolean;
  reference?: string;
  borrower_sha256?: string;
  countersigned_at?: string;
  final_sha256?: string;
  entries: Instrument[];
};

export async function requestOK(request: Requester, path: string, body?: unknown) {
  const res = await request(path, {
    cache: "no-store",
    ...(body ? { method: "POST", body: JSON.stringify(body) } : {}),
  });
  if (!res.ok) {
    const detail = (await res.json().catch(() => null))?.detail;
    throw Error(typeof detail === "string" ? detail : "Check the entered details and refresh the document.");
  }
  return res;
}

export async function downloadInstrument(request: Requester, path: string, item: Instrument) {
  const response = await requestOK(request, path + "/" + item.kind + "/pdf");
  return saveChecked(response, item.sha256, item.kind + "-" + path.split("/").pop() + "-r" + item.revision + ".pdf");
}

export async function saveChecked(response: Response, expected: string | undefined, filename: string) {
  const bytes = await response.arrayBuffer();
  if (globalThis.crypto?.subtle) {
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    const hex = Array.from(new Uint8Array(digest), x => x.toString(16).padStart(2, "0")).join("");
    if (hex !== expected) throw Error("File changed. Refresh before continuing.");
  } else if (response.headers.get("X-Content-SHA256") !== expected) {
    throw Error("Open this portal over HTTPS to check the signed copy.");
  }
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([bytes], { type: "application/pdf" }));
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}
