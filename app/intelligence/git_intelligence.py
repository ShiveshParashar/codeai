
from git import Repo
from app.services.repository_service import get_repository_path


def extract_git_history(repository_id: str, limit=50):

    repository_path = get_repository_path(repository_id)

    repo = Repo(repository_path)

    commits = []

    for commit in repo.iter_commits(max_count=limit):

        changed_files = list(commit.stats.files.keys())

        commits.append({
            "commit_sha": commit.hexsha,
            "author": str(commit.author),
            "message": commit.message.strip(),
            "date": commit.committed_datetime.isoformat(),
            "changed_files": changed_files,
            "total_changes": commit.stats.total
        })

    return commits
