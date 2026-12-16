# LLM experiment

This repository asks language models whether a mutant of a C program is equivalent to the original, then checks that judgment by execution. Proteum/IM generates the mutants and later scores the test cases the models propose.

Each model sees the original source, one mutant, and their diff. It must answer with one JSON object:

```json
{"equivalent": false, "stdin": "5\n", "rationale": "one sentence"}
```

A mutant is equivalent only when every input produces the same stdout and the same termination as the original. When `equivalent` is false, the script compiles both programs and feeds `stdin` to each. The test kills the mutant when the original finishes and the mutant prints different stdout, dies from a signal, or runs longer than `EXEC_TIMEOUT_SECONDS`. The printed output is what is compared. Those inputs become a Poke-Tool test set, which Proteum executes to produce a mutation score.

The subject program is `factorial.c`. It reads one integer from the keyboard and prints its factorial. A negative number prints `Error!`. It takes no command-line parameters, so a Poke-Tool case for it is a `tecN.tes` file.

Each student runs every model once per execution. An execution is a number from 1 to 10. The script stores execution 1 as `exec-01`, execution 2 as `exec-02`, and so on through `exec-10`. The results for one model are stored at:

```text
programs/<student-id>/exec-NN/factorial-<model>
```

`<student-id>` is the identifier you were given, such as `up704342`. Use your own identifier. `programs/up704342/exec-01/` is a completed execution already in the repository, not a directory to write into.

`scripts/run-execution.sh` is the command that runs an execution. It starts each step through `scripts/container.sh`. The container has Python, gcc, and Proteum. Run the experiment scripts there. Proteum's preprocessor is `proteuIMcpp` in `tools/ProteumIM64/bin`, and the container sets `PROTEUMIMHOME` to that directory. A host `python` command does not, and Proteum then creates a session with no functions.

## Before class

Do this before the session. Pulling the local models takes a long time and several tens of gigabytes.

1. Install Docker Engine and the Docker Compose plugin. `docker info` and `docker compose version` must succeed for your user, without `sudo`. On Linux, that means your user is in the `docker` group. Log out and back in after joining the group.

2. Install Git and `unzip`.

3. Install [Ollama](https://ollama.com) and make it accept connections from Docker. Ollama listens on `127.0.0.1` unless told otherwise, and the container cannot use that address. For the systemd service:

```bash
sudo systemctl edit ollama.service
```

Add these lines, then save:

```ini
[Service]
Environment="OLLAMA_HOST=0.0.0.0:11434"
```

```bash
sudo systemctl restart ollama
```

If you start Ollama by hand instead, use `OLLAMA_HOST=0.0.0.0:11434 ollama serve`.

4. Clone the repository and enter it:

```bash
git clone https://github.com/aurimrv/llm-experiment.git
cd llm-experiment
```

5. Pull the local models listed in `scripts/slms.txt`. Lines whose provider is `openrouter` are not pulled. Those models are `nvidia/nemotron-3-ultra-550b-a55b:free` and `meta/muse-ember-1.1:free`.

```bash
while IFS= read -r line; do
  line="${line%%#*}"
  line="${line//$'\r'/}"
  line="${line#"${line%%[![:space:]]*}"}"
  [[ -z "$line" ]] && continue
  [[ "${line%%,*}" == "ollama" ]] || continue
  rest="${line#*,}"
  ollama pull "${rest%%,*}"
done < scripts/slms.txt
```

`curl -fsS http://127.0.0.1:11434/api/tags` on the host should list those models.

6. Copy `llm-experiment-configuration-files.zip` into the repository directory and unpack it there. The archive supplies `.env`, including `OPENROUTER_API_KEY`. Do not create that file from `.env.example`.

```bash
unzip llm-experiment-configuration-files.zip
```

`LLM_PROVIDER`, `LLM_MODEL`, and `LLM_TEMPERATURE` are the defaults for a single equivalence command. `scripts/run-execution.sh` passes the provider and model for each line of `scripts/slms.txt`, so those three defaults are not what selects the class models. The other limits stay in `.env`:

| Variable | Role |
|---|---|
| `API_TIMEOUT_SECONDS` | Socket timeout for one chat completion |
| `API_MAX_RETRIES` | Retries for timeouts, connection errors, HTTP 429, and HTTP 5xx |
| `API_RETRY_BACKOFF_SECONDS` | First backoff delay when the server does not say how long to wait |
| `API_RETRY_BACKOFF_MAX_SECONDS` | Cap on that backoff |
| `API_MIN_INTERVAL_SECONDS` | Pause after every completed call. `3.5` stays under 20 requests/minute |
| `EXEC_TIMEOUT_SECONDS` | Time limit for each compiled program |
| `OLLAMA_THINK` | `false` asks Ollama for the JSON answer without a reasoning trace. `true` allows it |
| `OPENROUTER_REASONING` | `false` sends `reasoning.enabled=false`. `true` leaves the model's own default |

A 429 waits for `Retry-After` or `X-RateLimit-Reset` when that wait is under two minutes. A longer wait, an authentication failure, or an out-of-credit response stops the sweep. Start the same command again to continue.

7. Build the image once. This also confirms Docker can start the container:

```bash
scripts/container.sh --build true
```

8. Confirm the container can reach Ollama:

```bash
scripts/container.sh python -c '
from dotenv import load_dotenv
import os
import urllib.request
load_dotenv(".env")
url = os.environ["OLLAMA_BASE_URL"].rstrip("/") + "/api/tags"
urllib.request.urlopen(url, timeout=10)
print("Ollama is reachable from the container")
'
```

The class run does not need the Proteum window. `proteumim` is documented below for inspection only.

## Run an execution

From the repository root, with Ollama running. Replace `up000000` with your student id.

Every model in `scripts/slms.txt`, for one execution:

```bash
scripts/run-execution.sh --student up000000 --exec 1
```

One model for one execution. In `scripts/slms.txt` the model name is the second column. The third column is `true` or `false` and tells the runner whether that model must use reasoning.

```bash
scripts/run-execution.sh --student up000000 --exec 1 --model qwen3.5:9b
```

```bash
scripts/run-execution.sh --student up000000 --exec 1 --model nvidia/nemotron-3-ultra-550b-a55b:free
```

The next repetition is the same command with `--exec 2`, which is stored in `exec-02`. Execution 10 is stored in `exec-10`. Each number is a separate copy of the Proteum session. `--exec` accepts only 1 through 10.

For each model, the script unpacks `programs/factorial-X.zip` into `programs/<student-id>/<exec>/` and renames `factorial-X` to `factorial-<model>`. The archive is the prepared factorial session: source, mutants, and the Proteum database. The script then asks that model whether each mutant is equivalent, exports the killing inputs, runs them in Proteum, and writes an alive/dead CSV.

A model directory that already exists is continued. Answers already stored in its JSONL file are not requested again. If Proteum has already written a test report for that directory, the test set is not imported a second time. To start one model over, delete its directory and run that model again. That repeats the model calls.

If the command stops, run the same command again. It continues with the models and mutants that are not finished. A model that fails is reported at the end, and the following models are still run.

The files to keep for one model are the whole `factorial-<model>` directory. `result/` contains the JSONL answers and the CSV. `testset/` contains the Poke-Tool cases. `FACTORIAL_<timestamp>.lst` is the Proteum report. `result/<session>-mutant-status.csv` is the alive/dead list.

## Using `scripts/container.sh`

`scripts/container.sh` builds the `llm-experiment` image when that image is missing, then runs the rest of the command inside the container. The repository is mounted at `/work`, so sources, `.env`, sessions, and `result/` directories stay on the host. The container runs as the current user.

```bash
scripts/container.sh <command> [arguments]
```

The image is rebuilt when you pass `--build`, or when `docker image inspect llm-experiment` fails. Rebuild after `scripts/requirements.txt` or `docker/Dockerfile` changes.

```bash
# Shell inside the container. Proteum commands are already on PATH.
scripts/container.sh bash

# Rebuild, then open that shell.
scripts/container.sh --build bash
```

`proteumim` opens the ProteumIM window on the current display. ProteumIM is `wish` plus its Tcl files. The GUI also runs `xterm` when a test case is added from the window. Only that command shares `DISPLAY` and the X11 socket, and it grants the local user access to the X server. A command that compiles or calls an API does not mount the display.

```bash
scripts/container.sh proteumim
```

If the window does not appear, run `xhost +SI:localuser:$USER` on the host and start it again. On SELinux, a denial on `/tmp/.X11-unix` is fixed for this container with `docker compose run --security-opt label=disable`.

## What one model directory contains

`factorial.c` reads one integer and prints its factorial. `functions.txt` names the function under test, `main`. The Proteum session name is `FACTORIAL`. `mutants/` holds the sources the model sees. `result/` holds the JSONL answers, the CSV, and the alive/dead list. `testset/` holds the Poke-Tool files.

`scripts/run-execution.sh` creates this directory from `programs/factorial-X.zip` and runs steps 2 through 5. Step 1 is how that zip was built. Students do not run step 1.

The commands below are the same steps, with the paths filled in for one model directory. Run them from the repository root through `scripts/container.sh` only when you need to repeat a single step.

1. `01-prepare-program.py` creates the Proteum session and the mutant sources.
2. `02-ask-equivalence.py` asks the model about each mutant and checks the killing test.
3. `03-export-results.py` writes the CSV and the Poke-Tool test set.
4. `04-run-testset.py` imports that test set, executes the mutants, and writes the report.
5. `05-report-mutant-status.py` writes each mutant's current Proteum status, alive or dead.

## 1. Prepare a program

`01-prepare-program.py` needs `gcc` and the Proteum commands `test-new`, `instrum`, `muta-gen`, and `exemuta`. In `--base-dir` it does the following:

1. Compile `<program>.c` with `gcc <program>.c -o runner -lm -w -std=gnu89`. `-std=gnu89` accepts older C, including a `main` with no declared return type.
2. Create a Proteum test session named `--session`, with executable `runner`.
3. Instrument the program and compile that version as `runner_instr`.
4. Generate every unit mutant.
5. Mark a data-flow mutant anomalous when `gcc` or `clang` reports that it uses an uninitialized variable. The checked operators are `u-OEAA`, `u-OEBA`, `u-OESA`, `u-SSDL`, and the variable-replacement operators `u-VGAR` through `u-VLTR`, listed in `scripts/dataflow-operators-list.txt`. Their numbers are written to `mutants/anomalous.txt`, one mutant number per line, and their sources are not saved.
6. Compile each remaining mutant and the original program to object code with `gcc -std=gnu89` at no optimization, `-O`, `-O2`, and `-O3`. Both files are compiled under the same source name. A mutant whose object code matches the original at any of those settings is trivially equivalent. Its number is written to `mutants/equivalents-trivial.txt`, one mutant number per line, it is marked equivalent in the session, and its source is not saved.
7. Write the original program and each remaining mutant, without the Proteum preamble, to `<base-dir>/mutants/`.
8. Run `exemuta -exec -trace <session>` so the mutant database includes the anomalous and equivalent mutants, then write a test report with `report -tcase -L 447`. The file is `<session>_YYYYMMDD-HHMMSS.lst` in the program directory. Proteum adds the `.lst` suffix.

`--functions` is a text file with one function name per line. The script keeps each source from the line that defines one of those functions, such as `int main (void)`. For factorial the file is `programs/<student-id>/<exec>/factorial-<model>/functions.txt` and its only name is `main`.

```bash
scripts/container.sh python scripts/01-prepare-program.py \
  --base-dir programs/<student-id>/<exec>/factorial-<model> \
  --program factorial \
  --session FACTORIAL \
  --functions programs/<student-id>/<exec>/factorial-<model>/functions.txt
```

The mutant files are `mutants/original_FACTORIAL.c` and `mutants/muta<N>_FACTORIAL.c`. `mutants/anomalous.txt` and `mutants/equivalents-trivial.txt` list the mutants left out of that set. `02-ask-equivalence.py` skips every mutant number in those files.

## 2. Ask whether a mutant is equivalent

`02-ask-equivalence.py` sends each mutant to OpenRouter or Ollama. The container's `gcc` compiles with `-std=gnu89` and includes `tools/ProteumIM64/bin/proteum.h`, which supplies `__MAXINT__` and `__MININT__`.

`--mutants-dir` and `--session` are required. The directory must contain `original_<session>.c` and `muta<N>_<session>.c`. Pass `--last` or `--all` as well. A command with neither flag stops before any API call. `--last 2` checks mutants 0, 1, and 2.

Mutant numbers listed in `anomalous.txt` or `equivalents-trivial.txt`, in the same directory, are not sent to the model. Those files hold one mutant number per line. A missing file skips nothing.

```bash
# First three mutants (ids 0, 1, and 2) with the model from .env
scripts/container.sh python scripts/02-ask-equivalence.py \
  --mutants-dir programs/<student-id>/<exec>/factorial-<model>/mutants \
  --session FACTORIAL \
  --last 2

# Every mutant file for the session
scripts/container.sh python scripts/02-ask-equivalence.py \
  --mutants-dir programs/<student-id>/<exec>/factorial-<model>/mutants \
  --session FACTORIAL \
  --all

# Another OpenRouter model
scripts/container.sh python scripts/02-ask-equivalence.py \
  --mutants-dir programs/<student-id>/<exec>/factorial-<model>/mutants \
  --session FACTORIAL \
  --model anthropic/claude-3.5-sonnet \
  --last 2

# Local Ollama model. No API key is required.
scripts/container.sh python scripts/02-ask-equivalence.py \
  --mutants-dir programs/<student-id>/<exec>/factorial-<model>/mutants \
  --session FACTORIAL \
  --provider ollama \
  --model qwen2.5-coder:7b \
  --last 2
```

Results go to `<program>/result/<provider>__<model>.jsonl`, beside that program's `mutants` directory. For factorial that is `programs/<student-id>/<exec>/factorial-<model>/result/`. `--out` chooses another file. Mutant ids already in the file are skipped, so a stopped run resumes instead of calling the model twice.

Each mutant also gets `llm-logs/muta<N>.json` in the program directory. `exchanges` lists every call. `input` is the system and user messages sent, and `output` is the model reply. A repair request is a second exchange. An API failure stores the input, `output` null, and the error text.

Each line includes a `usage` object. `input_tokens` and `output_tokens` are the provider counts. `cost_usd` is the amount OpenRouter charged, in credits. `input_cost_usd` and `output_cost_usd` are the upstream prompt and completion charges when OpenRouter reports that split. A repair call adds its tokens and cost to the first call. Ollama rows use the local token counts and a cost of zero. A failed call stores nulls in `usage`.

Each line has a `status`:

| Status | Meaning |
|---|---|
| `killed` | The stdin finished on the original and exposed the mutant |
| `equivalent` | The model said equivalent. No test was run |
| `invalid_test` | The model said not equivalent, and the stdin did not expose the mutant |
| `oracle_failure` | The original timed out or died from a signal on that stdin |
| `compile_error` | `gcc` rejected the original or the mutant |
| `parse_error` | The answer was still not the JSON object after one repair request |
| `api_error` | The call failed for this mutant and the sweep continued |

## 3. Export a CSV and a test set

`03-export-results.py` reads one JSONL file and the Proteum session. It writes a CSV in the program's `result` directory and a Poke-Tool test set in a subdirectory of the program. `--out testset` creates `testset/` inside the model directory. The `--json` path is the file step 2 wrote. For `qwen3.5:9b` that file is `result/ollama__qwen3.5-9b.jsonl`.

Proteum reads two file names. `inputN.tes` holds command-line parameters. `tecN.tes` holds keyboard input. A program that accepts both gets both files with the same number. A program that accepts only one of them gets only that file. The current JSONL stores keyboard input in `stdin`. Command-line parameters are read from `parameters`, `argv`, or `command_line` when a record has one of those fields.

Duplicate inputs are stored once. `0` and `0` followed by a newline are the same keyboard input. A mutant with no input, including one the model called equivalent, does not add a test case. Step 4 imports the directory with `tcase -poke`.

```bash
scripts/container.sh python scripts/03-export-results.py \
  --program programs/<student-id>/<exec>/factorial-qwen3.5-9b \
  --json programs/<student-id>/<exec>/factorial-qwen3.5-9b/result/ollama__qwen3.5-9b.jsonl \
  --session FACTORIAL \
  --out testset
```

The CSV columns are mutant number, operator, status, input, original output, mutant output, input tokens, output tokens, input cost, output cost, and time spent. The operator comes from `muta -l`. Rows are sorted by mutant number. Mutants listed in `mutants/anomalous.txt` are included with status `anomalous`. Mutants listed in `mutants/equivalents-trivial.txt` are included with status `equivalent-trivial`. A mutant the model judged equivalent keeps the status `equivalent`. The two prepared statuses have empty input, output, token, cost, and time cells.

## 4. Run a test set

`04-run-testset.py` loads a Poke-Tool directory into one Proteum session, executes the mutants, and writes a report. `--program` is the directory that contains the session. `--testset` is the directory of `inputN.tes` and `tecN.tes` files. `--session` is the Proteum session name.

The import records the path taken by each test case. Proteum needs the original executable and the instrumented executable for that. The executable name comes from the session file. The script uses the first instrumented program it finds among `<executable>_instr` (`runner_instr` after step 1), `<executable>_inst`, `__<source>_inst`, and `<source>_inst`.

```bash
tcase -poke -DD <testset> -D <program> -DE <program> -E <executable> -EE <instrumented> -trace -f <first> -t <last> <session>
exemuta -exec -trace -v . <session>
report -tcase -L 447 -S <session>_<timestamp> <session>
```

`-L 447` is the most detailed test-case report this Proteum build can write. It includes the kill counts, whether each case is enabled, the keyboard input, and the program output. Level 511 would also print the execution time, the return code, and the command-line parameters, but that build crashes while printing the parameters.

`tcase` reads the terminal while it replays each test case. The script gives it a pseudo-terminal, so the import also works when standard input is not a terminal. `exemuta` prints one dot per mutant.

`--all` is the default and imports every numbered test case in the directory. `--first` and `--last` select an inclusive range. Test case numbers start at 1, matching the file names. `--last 2` imports cases 1 and 2 when `--first` is omitted. Each number in the range must have an `inputN.tes` file, a `tecN.tes` file, or both.

The selected files are added to the test cases already stored in the session. Proteum writes the `-L 447` report in the program directory and adds the `.lst` suffix. The file name is the session name, an underscore, and a `YYYYMMDD-HHMMSS` timestamp, for example `FACTORIAL_20261117-224530.lst`.

```bash
scripts/container.sh python scripts/04-run-testset.py \
  --program programs/<student-id>/<exec>/factorial-<model> \
  --session FACTORIAL \
  --testset programs/<student-id>/<exec>/factorial-<model>/testset
```

A shorter range:

```bash
scripts/container.sh python scripts/04-run-testset.py \
  --program programs/<student-id>/<exec>/factorial-<model> \
  --session FACTORIAL \
  --testset programs/<student-id>/<exec>/factorial-<model>/testset \
  --first 1 \
  --last 1
```

## 5. Report alive and dead mutants

`05-report-mutant-status.py` reads the session with `muta -l` and writes `result/<session>-mutant-status.csv` in the program directory. The columns are mutant number and status. Proteum's status word is stored in lowercase, so a killed mutant is `dead` and a mutant the test set did not kill is `alive`.

```bash
scripts/container.sh python scripts/05-report-mutant-status.py \
  --program programs/<student-id>/<exec>/factorial-<model> \
  --session FACTORIAL
```

For factorial that file is `programs/<student-id>/<exec>/factorial-<model>/result/FACTORIAL-mutant-status.csv`.

## Compare collected executions

`analysis/factorial-models/analyze_models.py` reads every complete execution under `programs/<student>/exec-XX`. It averages suggestion rate, precision, recall, mutation score, and unique tests for each model. A model that appears in one execution keeps that execution's values. The script also reads `programs/<student>/hardware-configuration.txt` and compares student means with the machine that repeated the execution.

```bash
python3 analysis/factorial-models/analyze_models.py
```

One student, or one execution:

```bash
python3 analysis/factorial-models/analyze_models.py --programs programs/up000000
python3 analysis/factorial-models/analyze_models.py --programs programs/up000000/exec-01
```
