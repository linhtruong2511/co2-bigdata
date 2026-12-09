"""In danh sách phụ thuộc (mỗi dòng một yêu cầu) của `pyproject.toml`: phần chung + các extra được chọn.

Dùng trong `deploy/api/Dockerfile` để cài thư viện nặng (torch, scikit-learn...) TRƯỚC khi chép mã nguồn,
nhờ vậy sửa code `src/` không làm mất cache layer cài thư viện. Đọc thẳng từ pyproject nên không phải
khai báo phiên bản ở hai nơi.

    python pyproject_deps.py api analysis analysis-dl > requirements.txt
"""

import sys
import tomllib


def main(extras: list[str]) -> int:
    with open("pyproject.toml", "rb") as f:
        project = tomllib.load(f)["project"]
    optional = project.get("optional-dependencies", {})
    unknown = [e for e in extras if e not in optional]
    if unknown:
        print(f"extra không tồn tại trong pyproject.toml: {', '.join(unknown)}", file=sys.stderr)
        return 1
    deps = list(project.get("dependencies", []))
    for e in extras:
        deps += optional[e]
    print("\n".join(dict.fromkeys(deps)))  # bỏ trùng, giữ thứ tự
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
