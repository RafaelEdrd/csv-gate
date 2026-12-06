# csv-gate

Porta de entrada para CSV: valida o arquivo contra um **contrato JSON versionado** antes de ele chegar ao banco, à planilha ou ao relatório. Se algo estiver fora do combinado, diz a linha, a coluna e o motivo. Nunca corrige em silêncio.

> Projeto de portfólio com **dados 100% sintéticos**. Sem dependências em tempo de execução (só a biblioteca padrão do Python 3.11+).

## Por que existe

A maioria dos erros de importação nasce de formatos que "quase" funcionam: `10.50` onde se esperava `10,50`, data `31/02`, ID com zero à esquerda virando número, linha com um campo a menos. O csv-gate trata isso como violação explícita, com código estável, para o erro aparecer na entrada e não três etapas depois.

## Uso

```
csv-gate validate DADOS.csv --contract contrato.json [--report saida.json] [--overwrite]
                            [--show-values] [--max-violations N] [--format text|json]
csv-gate check-contract contrato.json
```

| Saída | Significado |
|---|---|
| 0 | dados válidos |
| 1 | dados inválidos (há violações) |
| 2 | erro técnico: contrato inválido, arquivo ilegível, relatório já existe |

Separar 1 de 2 importa: um pipeline precisa distinguir "o dado está ruim" de "a ferramenta não conseguiu rodar".

## Exemplo real

Contrato em [`examples/pedidos.contract.json`](examples/pedidos.contract.json). Saída capturada rodando o próprio projeto:

```
$ csv-gate validate examples/pedidos_valido.csv --contract examples/pedidos.contract.json
VÁLIDO: pedidos_valido.csv (3 linhas de dados)

$ csv-gate validate examples/pedidos_invalido.csv --contract examples/pedidos.contract.json
INVÁLIDO: pedidos_invalido.csv (4 linhas de dados)
8 violação(ões): enum=1, pattern=1, range=2, row_shape=1, type=2, unique=1
  linha 3 [valor]: type: não é um decimal no formato declarado
  linha 3 [data]: type: data inválida ou fora do formato
  linha 3 [pedido_id]: unique: valor repetido na coluna 'pedido_id'
  linha 4 [cliente]: pattern: não bate com o padrão do contrato
  linha 4 [valor]: range: abaixo do mínimo 0.01
  linha 4 [data]: range: abaixo do mínimo 2026-01-01
  linha 4 [status]: enum: valor fora da lista do contrato
  linha 5: row_shape: 5 campos, o cabeçalho tem 6
```

## O contrato

Tipos: `string` (pattern, min_length, max_length), `integer` (min, max, allow_leading_zeros), `decimal` (min, max como texto com ponto, decimal_separator, thousands_separator, max_decimal_places), `date` (format obrigatório, min, max em AAAA-MM-DD), `enum` (values). Opções comuns: `required`, `nullable`, `unique`, `allow_surrounding_whitespace`. Também há `unique_together` e limites do arquivo (`encoding`, `delimiter`, `min_rows`, `max_rows`, `max_bytes`).

Decimais seguem o padrão brasileiro por padrão (`1.234,56`). Dinheiro usa `Decimal`, nunca `float`.

Padrões regex com repetição ilimitada aninhada (`(a+)+`) são recusados como risco de ReDoS (heurística, ver SECURITY.md). Um contrato mal formado é recusado com **todos** os problemas listados de uma vez: chave desconhecida, chave JSON repetida, regex quebrada, `min` maior que `max`, opção que não se aplica ao tipo.

## Decisões de design (e o que ficou de fora)

- **Estrito por padrão.** Espaços nas pontas, zeros à esquerda, separadores trocados e BOM são violações, não ajustes. Há opção explícita onde faz sentido.
- **Unicidade por coluna conta só valores válidos.** Um `id` repetido é duplicado mesmo que outra coluna da linha esteja errada; um valor que já falhou no tipo não entra na comparação.
- **Relatório determinístico.** Sem data/hora e sem caminho absoluto; traz o SHA-256 do CSV e do contrato. Mesma entrada, mesmo JSON.
- **Valores só com `--show-values`**, cortados em 60 caracteres, para o relatório não vazar dado.
- **Leitura incremental, duas passadas** (hash e validação). Medido com 40 MiB: pico de ~2 MiB de memória, fora os conjuntos de unicidade. O limite padrão de 50 MiB existe para o tempo, não para a memória.
- **Não infere schema, não corrige, não converte.** Só valida.
- **Não cobre** regras entre colunas além de `unique_together` (ex.: `fim >= inicio`).

## Testes

```
python -m pip install -e ".[dev]"
ruff check .
pytest -q
```

166 testes: conversores, contrato, validador, CLI, exemplos e um fuzz com 400 entradas de bytes aleatórios (semente fixa) que exige zero exceções. Uma checagem de mutação manual (trocar `<` por `<=`, `fullmatch` por `match`, desligar unicidade, etc.) apontou 3 lacunas na primeira versão dos testes; elas foram fechadas.

## Windows

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
pytest -q
csv-gate validate examples\pedidos_invalido.csv --contract examples\pedidos.contract.json
```

Os CSVs de exemplo ficam com o fim de linha original (`.gitattributes`), então o resultado é o mesmo em Windows e Linux.

## Licença

Sem licença de uso definida: todos os direitos reservados (ver `NOTICE.txt`).
