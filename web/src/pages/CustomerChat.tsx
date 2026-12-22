import { Phone } from "../parts/Phone";

export function CustomerChat({ id }: { id: string }) {
  return (
    <main className="customer">
      <Phone id={id} />
    </main>
  );
}
