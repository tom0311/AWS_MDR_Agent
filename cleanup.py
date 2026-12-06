"""Standalone cleanup script for MDR Deploy Wizard.

Deletes all CloudFormation stacks and resources created by the MDR tool.
Run this after testing is complete, or if you need a full reset.

Usage:
    python cleanup.py [--region REGION] [--profile PROFILE] [--delete-ddb] [--dry-run]

Examples:
    python cleanup.py --region us-east-1 --profile mdr-target
    python cleanup.py --region us-east-1 --profile mdr-target --delete-ddb
    python cleanup.py --region us-east-1 --profile mdr-target --dry-run
"""

import argparse
import sys
import time
import boto3
from botocore.exceptions import ClientError

from mdr_core.services.cleanup import CLEANUP_STACKS

DESCRIPTIONS = {
    "mdr-asr-orchestrator":   "Phase 4 - 官方 ASR 编排器",
    "mdr-routing":            "Phase 3 - 告警路由（EventBridge + SNS）",
    "mdr-foundation":         "Phase 1 - 基础层（CloudTrail + Config + Flow Logs + Budgets）",
    "MDR-CrossAccount-Role":  "Step 0 - 授权信任角色",
}

# Stacks to delete in reverse deployment order (single source: mdr_core.services.cleanup)
STACKS_TO_DELETE = [(name, DESCRIPTIONS.get(name, name)) for name in CLEANUP_STACKS]

DYNAMODB_TABLE = "MDR-DeploymentState"


def get_stack_status(cfn, stack_name: str) -> str | None:
    try:
        resp = cfn.describe_stacks(StackName=stack_name)
        return resp["Stacks"][0]["StackStatus"]
    except ClientError:
        return None


def delete_stack(cfn, stack_name: str, dry_run: bool) -> dict:
    status = get_stack_status(cfn, stack_name)

    if status is None:
        return {"status": "not_found"}

    if status == "DELETE_COMPLETE":
        return {"status": "already_deleted"}

    if dry_run:
        return {"status": "would_delete", "current_status": status}

    print(f"  删除中... (当前状态: {status})")
    cfn.delete_stack(StackName=stack_name)

    # Poll until done
    for _ in range(60):
        time.sleep(10)
        current = get_stack_status(cfn, stack_name)
        if current is None or current == "DELETE_COMPLETE":
            return {"status": "deleted"}
        if "FAILED" in current:
            return {"status": "failed", "current_status": current}
        print(f"  等待中... ({current})")

    return {"status": "timeout"}


def main():
    parser = argparse.ArgumentParser(description="MDR 资源清理工具")
    parser.add_argument("--region", default="us-east-1", help="AWS 区域 (默认: us-east-1)")
    parser.add_argument("--profile", default=None, help="AWS CLI profile 名称")
    parser.add_argument("--delete-ddb", action="store_true", help="同时删除 DynamoDB 状态表")
    parser.add_argument("--dry-run", action="store_true", help="预演模式，不实际删除")
    args = parser.parse_args()

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    cfn = session.client("cloudformation")

    # Show target account
    try:
        sts = session.client("sts")
        identity = sts.get_caller_identity()
        print(f"\n目标账户: {identity['Account']} ({args.region})")
        print(f"操作身份: {identity['Arn']}")
    except Exception as e:
        print(f"无法获取账户信息: {e}")
        sys.exit(1)

    if args.dry_run:
        print("\n[预演模式] 以下资源将被删除（实际未执行）:\n")
    else:
        print(f"\n将删除以下 {len(STACKS_TO_DELETE)} 个堆栈:\n")

    for stack_name, desc in STACKS_TO_DELETE:
        status = get_stack_status(cfn, stack_name)
        exists = "✓ 存在" if status and status != "DELETE_COMPLETE" else "✗ 不存在"
        print(f"  {exists}  {stack_name}")
        print(f"          {desc}")

    if not args.dry_run:
        confirm = input("\n确认删除? 输入 'yes' 继续: ").strip()
        if confirm.lower() != "yes":
            print("已取消。")
            sys.exit(0)

    print("\n开始清理...\n")
    results = []

    for stack_name, desc in STACKS_TO_DELETE:
        print(f"[{stack_name}] {desc}")
        result = delete_stack(cfn, stack_name, args.dry_run)
        status_label = {
            "deleted": "✅ 已删除",
            "not_found": "⏭  不存在（跳过）",
            "already_deleted": "⏭  已删除（跳过）",
            "would_delete": f"🔍 预演：将删除（当前 {result.get('current_status')}）",
            "failed": f"❌ 删除失败（{result.get('current_status')}）",
            "timeout": "⚠️  等待超时",
        }.get(result["status"], result["status"])
        print(f"  {status_label}\n")
        results.append((stack_name, result))

    # Delete DynamoDB table if requested
    if args.delete_ddb:
        print(f"[DynamoDB] {DYNAMODB_TABLE}")
        if args.dry_run:
            print("  🔍 预演：将删除 DynamoDB 表\n")
        else:
            try:
                ddb = session.client("dynamodb")
                ddb.delete_table(TableName=DYNAMODB_TABLE)
                print("  ✅ DynamoDB 表已删除\n")
            except ClientError as e:
                if "ResourceNotFoundException" in str(e):
                    print("  ⏭  表不存在（跳过）\n")
                else:
                    print(f"  ❌ 删除失败: {e}\n")

    # Summary
    print("=" * 50)
    deleted = sum(1 for _, r in results if r["status"] == "deleted")
    skipped = sum(1 for _, r in results if r["status"] in ("not_found", "already_deleted"))
    failed = sum(1 for _, r in results if r["status"] in ("failed", "timeout"))
    print(f"清理完成: {deleted} 已删除, {skipped} 跳过, {failed} 失败")
    if args.dry_run:
        print("（预演模式：无实际操作）")
    print("=" * 50)

    sys.exit(1 if failed > 0 else 0)


if __name__ == "__main__":
    main()
