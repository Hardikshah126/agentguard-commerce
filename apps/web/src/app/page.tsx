/**
 * Day 1 application shell only. Per docs/implementation-plan.md, the
 * Customer Shopping / AgentGuard / Audit views are not built until Day 2+.
 * This page exists to prove the frontend builds and starts — nothing more.
 */
export default function Home() {
  return (
    <main className="flex flex-1 flex-col items-center justify-center gap-2 p-8 text-center">
      <h1 className="text-2xl font-semibold">AgentGuard Commerce</h1>
      <p className="text-sm text-neutral-500">
        Day 1 foundation shell. Shopping UI arrives Day 2+.
      </p>
    </main>
  );
}
