# wmyblog-ai

AI experiments and tools for the wmyblog project.

## Project Structure

- `src/` — Source code for AI modules and scripts
- `data/` — Data files (not tracked in git)
- `notebooks/` — Jupyter notebooks for exploration and prototyping
- `.venv/` — Python virtual environment (not tracked in git)

## Setup

1. Create and activate a virtual environment:
   ```sh
   python -m venv venv
   .\venv\Scripts\activate
   ```
   Or use `uv`:
   ```sh
   uv venv
   .\venv\Scripts\activate
   ```

2. Install the package in editable mode:
   ```sh
   uv pip install -e .
   ```

3. Install additional dependencies as needed:
   ```sh
   uv pip install <package-name>
   ```

## Development

- Place your main Python modules in `src/`.
- Use `notebooks/` for experiments and data exploration.
- Keep large data files in `data/` (excluded from git).

## Version Control

- This project uses git. See `.gitignore` for excluded files and folders.

## License

MIT License (or specify your own)
