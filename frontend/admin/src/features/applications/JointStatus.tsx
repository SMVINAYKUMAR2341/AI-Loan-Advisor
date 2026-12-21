import { useAdminFeed } from "@/hooks/use-admin-feed";
import { apiFetch } from "@/services/api";

export function JointStatus({applicationId}: {applicationId: string}) {
    const query = useAdminFeed("joint-" + applicationId, () =>
        apiFetch<{invitation: null | {status: string; updated_at: string}}>("/admin/joint/" + applicationId));
    const invite = query.data?.invitation;
    return <div className="mt-3 border-l-2 border-teal-600 pl-3 text-sm text-gray-300">
        <strong>Co-borrower invitation</strong>
        <p>{query.isError ? "Unable to refresh consent" : query.isLoading ? "Checking…" :
            invite ? invite.status + " · " + new Date(invite.updated_at).toLocaleString() : "No invitation sent"}</p>
        <p>Independent identity verification is outstanding. Do not include the second income.</p>
    </div>;
}
