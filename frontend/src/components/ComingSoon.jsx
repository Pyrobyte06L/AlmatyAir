import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

// Заглушка для вкладок, у которых ещё нет готового эндпоинта или интерфейса
export default function ComingSoon({ title, text }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        <CardDescription>{text}</CardDescription>
      </CardHeader>
    </Card>
  );
}