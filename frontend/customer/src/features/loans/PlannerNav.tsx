import { Calculator, ChevronRight, Home, LayoutDashboard, LockKeyhole, LogIn, Search } from "lucide-react";

export function PlannerNav({page}: {page: "estimate" | "schemes"}) {
  const signedIn = !!(localStorage.getItem("access_token") || sessionStorage.getItem("access_token"));
  return <>
    <aside className="ep-sidebar">
      <a className="ep-brand" href="/"><Home/><div>LoanAdvisor<small>Banking Portal</small></div></a>
      <nav aria-label="Planning tools">
        <a href="/estimate" aria-current={page==="estimate"?"page":undefined}>
          <Calculator/><span>Private estimate<small>Plan your repayments</small></span><ChevronRight/>
        </a>
        <a href="/schemes" aria-current={page==="schemes"?"page":undefined}>
          <Search/><span>Find schemes<small>Compare funding options</small></span><ChevronRight/>
        </a>
      </nav>
    </aside>
    <header>
      <a className="ep-mobile-brand" href="/"><Home/>LoanAdvisor</a>
      <span><LockKeyhole/> Private planning</span>
      {signedIn ? <a href="/dashboard"><LayoutDashboard/>Dashboard</a> :
        <a href={page==="schemes"?"/login?next=schemes":"/login"}><LogIn/>Sign in</a>}
    </header>
  </>;
}
