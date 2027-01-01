import type { Sufficiency } from "@/lib/api/evidence";

export function CanonSupport({ result }: { result: Sufficiency }) {
  return <div role="status">
    <p><strong>Canon · {result.decision}</strong> {result.reason}</p>
    {result.decision === "supported" && result.path &&
      <p className="break-words font-medium">Answer · {result.answer}</p>}
  </div>;
}

export function SupportLabel({ result, id }: { result: Sufficiency; id: string }) {
  if (result.decision !== "supported") return null;
  const step = (result.path ?? [result.id]).indexOf(id);
  if (step < 0) return null;
  return <p className="font-medium">{result.path
    ? `Step ${step + 1} of ${result.path.length}` : "Supporting fact"}</p>;
}
