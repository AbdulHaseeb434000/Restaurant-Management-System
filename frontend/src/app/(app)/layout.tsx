import AppShell from "@/components/AppShell";
import { PrintProvider } from "@/components/PrintProvider";

export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <PrintProvider>
      <AppShell>{children}</AppShell>
    </PrintProvider>
  );
}
