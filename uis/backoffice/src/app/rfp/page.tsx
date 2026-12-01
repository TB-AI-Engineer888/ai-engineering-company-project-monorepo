import dynamic from "next/dynamic";

const RfpIntake = dynamic(
  () => import("@/components/rfp-intake").then((mod) => mod.RfpIntake),
  {
    loading: () => <p className="text-sm text-muted-foreground">Loading RFP intake…</p>,
  },
);

export default function RfpPage() {
  return <RfpIntake />;
}
