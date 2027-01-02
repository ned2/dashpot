"""Expose Cleanup preview, default and retained choices, and confirmed execution through one seam."""

from .adapter import CleanupAdapter as CleanupAdapter
from .adapter import FinishedCleanupAdapter as FinishedCleanupAdapter
from .adapter import GitCleanupAdapter as GitCleanupAdapter
from .adapter import (
    GitFinishedCleanupAdapter as GitFinishedCleanupAdapter,
)
from .finished import FinishedCheck as FinishedCheck
from .finished import finished_line as finished_line
from .finished import kept_block_note as kept_block_note
from .finished_worktrees import FinishedWorktree as FinishedWorktree
from .finished_worktrees import FinishedWorktreeList as FinishedWorktreeList
from .finished_worktrees import UnfinishedWorktree as UnfinishedWorktree
from .finished_worktrees import WorktreeRemoval as WorktreeRemoval
from .finished_worktrees import describe_removal as describe_removal
from .finished_worktrees import describe_removals as describe_removals
from .finished_worktrees import removal_summary as removal_summary
from .override import DESPITE_SUBAGENTS_FLAG as DESPITE_SUBAGENTS_FLAG
from .override import NO_ACKNOWLEDGEMENT as NO_ACKNOWLEDGEMENT
from .override import Acknowledgement as Acknowledgement
from .override import ListedSubagents as ListedSubagents
from .override import lifted as lifted
from .override import listed_by as listed_by
from .override import listed_in as listed_in
from .override import override_offer as override_offer
from .override import (
    parse_despite_subagents as parse_despite_subagents,
)
from .override import warned_of as warned_of
from .override import worktree_target as worktree_target
from .perform import (
    CHANGED_SINCE_PREVIEW as CHANGED_SINCE_PREVIEW,
)
from .perform import CleanupConfirmation as CleanupConfirmation
from .perform import CleanupReport as CleanupReport
from .perform import Outcome as Outcome
from .perform import TargetResult as TargetResult
from .perform import Vacate as Vacate
from .perform import cleanup_git as cleanup_git
from .perform import (
    describe_cleanup_report as describe_cleanup_report,
)
from .perform import perform_cleanup as perform_cleanup
from .preview import SUB_AGENT_SCOPE as SUB_AGENT_SCOPE
from .preview import (
    describe_cleanup_preview as describe_cleanup_preview,
)
from .preview import inspect_cleanup as inspect_cleanup
from .preview import sub_agent_scope as sub_agent_scope
from .preview import sub_agent_warning_lines as sub_agent_warning_lines
from .preview import unchecked_processes_note as unchecked_processes_note
from .preview import unlisted_worker_notes as unlisted_worker_notes
from .protection import protected_checkouts as protected_checkouts
from .selection import default_choices as default_choices
from .selection import primary_target as primary_target
from .selection import retained_choices as retained_choices
from .sub_agents import SubagentExplanation as SubagentExplanation
from .sub_agents import explain_sub_agents as explain_sub_agents
from .sub_agents import explain_warning as explain_warning
from .targets import (
    BranchCleanupRequest as BranchCleanupRequest,
)
from .targets import CleanupBlocker as CleanupBlocker
from .targets import CleanupError as CleanupError
from .targets import CleanupPreview as CleanupPreview
from .targets import CleanupRequest as CleanupRequest
from .targets import CleanupTarget as CleanupTarget
from .targets import IntegrationFact as IntegrationFact
from .targets import SubagentWarning as SubagentWarning
from .targets import TargetKind as TargetKind
from .targets import UnlistedWorker as UnlistedWorker
from .targets import UnreadAssignments as UnreadAssignments
from .targets import (
    WorktreeCleanupRequest as WorktreeCleanupRequest,
)
