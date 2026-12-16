# http-workload-client 0.2.3 (P3, avería 33)

La 0.2.2 (`workloads/http-workload-client/`, que sigue siendo la del client de cloud) más
`CA_FILE`: certificado de la CA con que se valida el servidor cuando `TARGET_URL` es https
(decisión T2 de la avería 33, aprobada por el autor el 10-12-2026: solo el client de edge va por
TLS, a través de la pasarela `tls-gateway`). Con `TARGET_URL` http y sin `CA_FILE` se comporta
exactamente como la 0.2.2. Este README no entra en la imagen (el Dockerfile solo copia `app/` y
`requirements.txt`).

Un fallo de validación del certificado cuenta como `connection_error` (como cualquier
`aiohttp.ClientError`) y deja el motivo en `/status` (`last_error`).
