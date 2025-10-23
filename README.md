# http2hydra

![http2hydra logo](img/http2hydra.png)

**Version 1.0 — built by h3xh7wk**

http2hydra turns a captured HTTP(S) request into a production-ready `hydra`
command. Feed it an intercepted login attempt, mark the credential fields, and
it assembles a safe command that respects modern Hydra syntax, headers, custom
payloads, and advanced options.

## Key features

- Guided, fully interactive CLI with arrow-key navigation, incremental search,
  Esc-powered step back support, and prompts that use the full "yes" / "no"
  wording.
- Automatic parsing of GET/POST form data, JSON payloads, cookies, headers,
  anti-CSRF tokens, and arbitrary payloads while preserving original encoding.
- Smart wordlist discovery that starts at the filesystem root and recommends
  common dictionaries such as `rockyou.txt`, with manual entry and search when
  needed.
- Optional advanced tuning for threads, retries, SSL, resume files, verbosity,
  smart password rules, multi-host scanning, and more—mirroring Hydra v9.5
  capabilities.
- Output tailored for Hydra v9.5+, including safe escaping for headers,
  optional parameters, and failure indicators so the final command executes
  cleanly.

## Installation

The project ships with a modern `pyproject.toml` so it can be installed with
standard tooling. From a clean checkout run:

```bash
python3 -m pip install .
```

To install directly from a Git repository:

```bash
python3 -m pip install git+https://github.com/h3xh7wk/http2hydra.git
```

Both commands will expose a system-wide `http2hydra` executable via the Python
environment’s bin directory.

## Usage

Capture a raw HTTP request (for example with Burp Suite), save it to a file, and
run:

```bash
http2hydra -r request.txt
```

Follow the interactive prompts to:

1. Confirm HTTPS detection and review the parsed request.
2. Select username and password parameters using the arrow-key menu.
3. Choose the brute-force mode and browse to preferred wordlists.
4. Provide a failure indicator and optional advanced Hydra flags.

The tool prints a single ready-to-run Hydra command tailored to your inputs.

For scripted usage or extra guidance, explore:

```bash
http2hydra --help
http2hydra --help-menu
```

## Development

- Python 3.9 or newer is required.
- Run the test suite with `pytest` to verify parsing, command rendering, and
  discovery utilities.
- Lint or compile modules with `python -m compileall http2hydra http2hydra.py`.

## Interactive workflow walkthrough

Launching `http2hydra -r request.txt` starts a step-by-step session:

1. **Request review** – The tool displays the parsed method, host, headers,
   cookies, and payload, then asks if adjustments are needed.
2. **Parameter selection** – Use the arrow keys to highlight parameters and
   assign them as username, password, or fixed values. Type to filter long
   lists; press **Enter** to choose; press **Esc** to revisit the previous
   step.
3. **Brute-force strategy** – Pick between username enumeration, password
   brute force, or combined lists. The menu indicates which Hydra switches will
   be used for each choice.
4. **Wordlist discovery** – Begin at the filesystem root, drilling down
   directory by directory until the desired file (for example,
   `/usr/share/wordlists/rockyou.txt`) is selected. Manual entry is available at
   any point.
5. **Advanced options** – When enabled, configure concurrency, timeout,
   verbosity, resume files, SSL, IPv6, module arguments, and other Hydra flags
   using the same interactive controls.
6. **Confirmation** – Review a summary of the chosen options before the tool
   prints the single Hydra command.

## Hydra command anatomy

Every generated command follows a predictable structure. The example below is
annotated inline so you can see how each tag maps to prompts and options:

```bash
hydra \
  -L /usr/share/wordlists/usernames.txt \   # username wordlist selected in the menu (-L)
  -P /usr/share/wordlists/passwords.txt \   # password wordlist selected in the menu (-P)
  -t 16 \                                   # parallel tasks chosen under advanced options (-t)
  -w 45 \                                   # response wait time override (-w)
  -f \                                      # stop after the first valid credential (-f)
  -o hits.txt \                             # output file path if requested (-o)
  testhtml5.vulnweb.com \                   # host extracted from the HTTP request
  http-post-form \                          # Hydra module selected from HTTP method and scheme
  "/login:username=^USER^&password=^PASS^:  # request path and parameter template
    H=Cookie\: session=ABC123 \             # preserved headers (colons escaped for Hydra)
    H=User-Agent\: Mozilla/5.0 \            # additional headers kept from the request
    F=Login\ failed"                        # failure indicator supplied during prompting
```

Hydra substitutes `^USER^` and `^PASS^` with values from the chosen lists while
replaying the captured request and inspecting the response for the failure
indicator or success conditions you provided.
