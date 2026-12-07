# GitHub setup — step by step (first time)

**Key ideas:**
- **Git** keeps the history of your files on your computer.
- **GitHub** is the online copy your team shares.
- A **commit** is a saved snapshot.
- A **push** uploads your commits to GitHub; a **pull** downloads your teammates' commits.
- A **branch** is a parallel copy where you work without breaking `main`.
- A **pull request (PR)** asks to merge a branch into `main`, so a teammate can review it first.

## 1. Create the repository on github.com (owner, once)
1. Go to github.com and click **+ (top right) → New repository**.
2. Name it `applebees-fraud-detection`, set **Visibility: Private**, and leave **"Add a README" unchecked** (we already have one).
3. Click **Create repository** and copy the URL (`https://github.com/<your-user>/applebees-fraud-detection.git`).
4. **Settings → Collaborators → Add people:** add your two teammates (and the judges if they ask for access).

## 2. Create a token to push from your Mac (once)
GitHub no longer accepts your password in the terminal; it uses a **personal access token (PAT)**.
1. On GitHub, go to your photo → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
2. **Repository access:** only `applebees-fraud-detection`. **Permissions:** *Contents: Read and write*.
3. Copy the token, and store it somewhere safe. It is shown only once.

## 3. First push (owner, once)
The local repository and first commit are already prepared. In the terminal:
```bash
cd ~/Ray/applebees-fraud-detection
git remote add origin https://github.com/<your-user>/applebees-fraud-detection.git
git push -u origin main
```
When asked, enter your GitHub **username** and paste the **token** as the password. macOS remembers it in the Keychain.

## 4. Connect GitHub to Databricks (each teammate, once)
1. In Databricks: your user icon → **Settings → Linked accounts → Git integration → Add Git credential**.
   Choose **GitHub**, then link it with the GitHub app or paste a PAT.
2. **Workspace → your folder → Create → Git folder**, paste the repo URL, then **Create**.

Each teammate now has their own copy of the code inside Databricks. They can switch branches, commit and push from the Git folder UI.

## 5. Daily workflow (everyone)
```bash
git checkout main && git pull                 # start from the latest version
git checkout -b feature/store-alerts          # 1 branch per task
# ... edit files ...
pytest -q                                     # run the tests
databricks bundle deploy -t dev               # try it in your personal dev schema
git add -A && git commit -m "Add weekly store alert"   # save a snapshot
git push -u origin feature/store-alerts       # upload the branch
```
Then, on GitHub:
1. Click **Compare & pull request**.
2. A teammate reviews it, and CI runs the tests and `bundle validate`.
3. **Merge** the pull request.
4. The owner deploys to production: `git checkout main && git pull && databricks bundle deploy -t prod`.

## 6. Enable CI (optional, owner)
1. On GitHub, go to **Settings → Secrets and variables → Actions → New repository secret**:
   - `DATABRICKS_HOST` = `https://<your-workspace>.cloud.databricks.com`
   - `DATABRICKS_TOKEN` = a Databricks token (Databricks → Settings → Developer → Access tokens).
2. Without these secrets, the unit tests still run and `bundle-validate` is skipped with a notice (it does not fail).

## Never commit
Raw data, CSV/JSON exports, tokens or passwords. The `.gitignore` already blocks the data files, so always check
`git status` before committing.
