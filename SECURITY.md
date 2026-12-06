# Segurança

O csv-gate lê arquivos que você não controla. Por isso:

- Não executa nada do CSV nem do contrato (sem `eval`, sem formatos de data livres).
- Expressões regulares do contrato têm tamanho limitado e são compiladas na leitura do contrato. Padrões com repetição ilimitada dentro de outra repetição, como `(a+)+`, são recusados (medido: com 26 caracteres um desses levou 2,3 s, dobrando a cada caractere). É uma **heurística**: não pega todos os casos (por exemplo alternâncias sobrepostas como `(a|a)+`), e o Python não oferece timeout para `re`. Revise contratos de terceiros.
- Limites de bytes (50 MiB), de linhas (1.000.000) e de tamanho de campo (1 MiB) são padrões, ajustáveis no contrato.
- Valores do dado não saem no relatório a menos que você use `--show-values`.
- O relatório não grava caminhos absolutos nem data/hora.
- O projeto usa só dados sintéticos. Não coloque dados reais de clientes nos exemplos nem nos issues.

Para reportar uma vulnerabilidade, abra uma issue sem anexar dados reais ou contate o autor pelo perfil do GitHub.
