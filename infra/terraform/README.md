# Wdrożenie w AWS

Architektura: plik z logami lub zgłoszeniami wrzucony do `s3://<bucket>/incoming/`
uruchamia Lambdę (obraz kontenera z ECR), która klasyfikuje incydenty przez Claude API
i zapisuje wynik do `results/<nazwa>.jsonl`. Klucz API leży w AWS Secrets Manager.

```mermaid
flowchart LR
    U[Użytkownik / system] -->|aws s3 cp| IN[S3 incoming/]
    IN -->|ObjectCreated| L[Lambda: logtriage]
    SM[Secrets Manager: klucz API] -->|GetSecretValue| L
    L -->|HTTPS| C[Claude API]
    L --> OUT[S3 results/]
    L --> CW[CloudWatch Logs]
```

## Kroki

```bash
cp infra/terraform/terraform.tfvars.example infra/terraform/terraform.tfvars   # wpisz alert_email
aws sts get-caller-identity                    # sprawdź, czy jesteś zalogowany
./scripts/deploy_aws.sh                        # infrastruktura + obraz + Lambda

# klucz API do Secrets Manager (bez zapisu w historii basha i w tfstate)
read -rsp "Klucz: " K && aws secretsmanager put-secret-value \
  --secret-id logtriage/anthropic-api-key --secret-string "$K"; unset K; echo

# test (polecenia wypisuje też terraform output try_it)
aws s3 cp data/samples/tickets.csv s3://$(terraform -chdir=infra/terraform output -raw bucket)/incoming/tickets.csv
aws logs tail /aws/lambda/logtriage --since 5m
```

Sprzątanie: `terraform -chdir=infra/terraform destroy -var alert_email=x@example.com`

## Bezpieczeństwo i koszty

- Klucz API nie jest w kodzie, obrazie, zmiennych Lambdy ani w `terraform.tfstate`.
- Rola Lambdy może tylko: czytać `incoming/*`, czytać i pisać `results/*` (sprawdzenie, czy plik
  był już przetworzony), czytać jeden sekret, pisać logi i wysyłać do kolejki nieudanych zdarzeń.
- Bucket: brak dostępu publicznego, szyfrowanie, tylko HTTPS, pliki usuwane po 14 dniach.
- Lambda reaguje tylko na `incoming/`, a pisze do `results/`, więc nie wywoła samej siebie.
- Limit 50 incydentów na plik i budżet AWS z alertem e-mail. Limit wydatków na API ustaw
  osobno w console.anthropic.com.
- Szacunek kosztów przy małym ruchu: Lambda i S3 mieszczą się w darmowym limicie,
  Secrets Manager ok. 0,40 USD/mies., ECR kilka centów miesięcznie (0,10 USD za GB).
  Klasyfikacja na Haiku: ok. 0,0003 USD za incydent.

## Odporność na błędy

- Zdarzenie z S3 może przyjść dwa razy. Wynik ma w metadanych `source-etag` pliku wejściowego,
  więc powtórka dla tego samego pliku jest pomijana bez wywołań API.
- Na 30 s przed limitem czasu Lambda przestaje brać nowe incydenty i zapisuje częściowy wynik
  (nieprzetworzone mają `"skipped": "time budget"`). Taki wynik nie blokuje ponowienia.
- Nieudane wywołanie jest ponawiane raz, potem zdarzenie trafia do kolejki SQS
  (darmowy limit: milion zapytań miesięcznie). Podgląd:

```bash
QUEUE=$(terraform -chdir=infra/terraform output -raw failed_events_queue)
aws sqs get-queue-attributes --queue-url "$QUEUE" --attribute-names ApproximateNumberOfMessages
aws sqs receive-message --queue-url "$QUEUE" --max-number-of-messages 1
```
