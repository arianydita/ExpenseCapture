import Link from "next/link";

export default function Landing() {
  return (
    <section className="mx-auto max-w-3xl py-10 text-center">
      <h1 className="text-3xl font-bold tracking-tight text-brand sm:text-4xl">Receipts in. A checked claim out.</h1>
      <p className="mx-auto mt-4 max-w-2xl text-slate-600">
        Upload receipts from any country. The AI reads each one and shows how sure it is. Amounts are converted with the
        real exchange rate for each receipt date, problems and policy breaches are flagged, and you approve every value
        before anything is submitted.
      </p>
      <div className="mt-10 grid gap-4 sm:grid-cols-2">
        <Link href="/dashboard" className="card group text-left hover:border-brand">
          <span className="text-lg font-semibold group-hover:text-brand">Dashboard →</span>
          <span className="mt-1 block text-sm text-slate-600">Claims, approvals, spending charts and questions about spending.</span>
        </Link>
        <Link href="/capture" className="card group border-brand/40 text-left hover:border-brand">
          <span className="text-lg font-semibold group-hover:text-brand">Capture Claim →</span>
          <span className="mt-1 block text-sm text-slate-600">Chat with the agent, upload up to 10 receipts, review, submit.</span>
        </Link>
      </div>
      <ul className="mx-auto mt-10 grid max-w-2xl gap-2 text-left text-sm text-slate-600 sm:grid-cols-2">
        <li>✓ The AI never invents a number. Unreadable fields stay empty and flagged.</li>
        <li>✓ Currency maths is done in code with Frankfurter API rates.</li>
        <li>✓ Policy checks are cited to clauses of policy v1.3.</li>
        <li>✓ Approvals: Manager → Division Head (if needed) → Finance.</li>
      </ul>
    </section>
  );
}
