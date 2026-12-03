"""IDs only. All external operations belong to retryable activities."""

from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError


@workflow.defn(name="nexweave.reference.v1")
class ReferenceWorkflow:
    @workflow.run
    async def run(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            result: dict[str, Any] = await workflow.execute_activity(
                "nexweave.reference.execute",
                payload,
                task_queue=payload["activity_task_queue"],
                start_to_close_timeout=timedelta(minutes=15),
                heartbeat_timeout=timedelta(seconds=15),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
            return result
        except ActivityError:
            await workflow.execute_activity(
                "nexweave.reference.fail",
                payload,
                task_queue=payload["activity_task_queue"],
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=5),
            )
            raise
