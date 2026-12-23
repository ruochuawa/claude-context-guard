import json
import tempfile
import unittest
from unittest import mock
from pathlib import Path
import context_guard as guard


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.home=Path(self.temp.name)
        self.transcript=self.home/'projects'/'test'/'session.jsonl';self.transcript.parent.mkdir(parents=True)
        self.transcript.touch()
    def tearDown(self):self.temp.cleanup()
    def append(self,row):
        with self.transcript.open('a',encoding='utf-8') as output:output.write(json.dumps(row)+'\n')
    def assistant(self,size,identity='one',entrypoint='claude-vscode',output=0):
        self.append({'type':'assistant','entrypoint':entrypoint,'message':{'id':identity,'usage':{'input_tokens':2,'cache_read_input_tokens':size-2,'output_tokens':output}}})
    def run_hook(self,event='UserPromptSubmit',**extra):
        return guard.evaluate({'hook_event_name':event,'transcript_path':str(self.transcript),'cwd':str(self.home),'prompt':'continue',**extra},self.home)
    def test_small_context_allowed_and_cumulative_total_is_not_used(self):
        for n in range(10):self.assistant(20000,str(n))
        self.assertEqual(self.run_hook(),{})
    def test_warning_at_150k_only_once_until_context_is_small(self):
        self.assistant(150000)
        self.assertIn('systemMessage',self.run_hook());self.assertEqual(self.run_hook(),{})
        self.assistant(20000,'small');self.run_hook();self.assistant(210000,'large')
        self.assertIn('systemMessage',self.run_hook())
    def test_250k_blocks_prompt_without_echoing_original_prompt(self):
        self.assistant(250000)
        result=self.run_hook(prompt='PRIVATE-DO-NOT-ECHO')
        self.assertEqual(result['decision'],'block');self.assertNotIn('PRIVATE-DO-NOT-ECHO',json.dumps(result))
        self.assertTrue(result['hookSpecificOutput']['suppressOriginalPrompt'])
    def test_batch_stops_entire_loop_not_only_one_tool(self):
        self.assistant(420000)
        result=self.run_hook('PostToolBatch',tool_calls=[])
        self.assertIs(result['continue'],False);self.assertIn('stopReason',result)
    def test_recovery_commands_are_not_locked_out(self):
        self.assistant(420000);self.run_hook()
        for command in ('/compact','/compact 保留目标与代码变化','/clear','/new','/context','/usage','/hooks'):
            self.assertEqual(self.run_hook(prompt=command),{},command)
        self.assertEqual(self.run_hook(prompt='please compact later')['decision'],'block')
    def test_postcompact_clears_latch_without_rereading_old_usage(self):
        self.assistant(250000);self.run_hook();self.run_hook('PostCompact')
        self.assertEqual(self.run_hook(),{})
        self.assistant(20000,'after');self.assertEqual(self.run_hook(),{})
    def test_native_compaction_boundary_discards_precompact_usage(self):
        self.assistant(250000);self.run_hook()
        self.append({'type':'system','subtype':'compact_boundary'})
        self.assertEqual(self.run_hook(),{})
    def test_missing_first_transcript_is_allowed_not_broken(self):
        self.transcript.unlink()
        result=guard.evaluate({'hook_event_name':'UserPromptSubmit','transcript_path':str(self.transcript),'prompt':'new'},self.home,'claude-vscode')
        self.assertEqual(result,{})
    def test_headless_and_excluded_dirs_are_skipped(self):
        self.assistant(250000,entrypoint='cli')
        self.assertEqual(self.run_hook(),{})
        self.assistant(250000,'vscode')
        with mock.patch.object(guard,'EXCLUDED_DIRS',(str(self.home/'bot'),)):
            self.assertEqual(self.run_hook(cwd=str(self.home/'bot'/'data')),{})
            self.assertEqual(self.run_hook()['decision'],'block')
    def test_streaming_chunks_merge_counters_but_not_across_calls(self):
        self.append({'type':'assistant','entrypoint':'claude-vscode','message':{'id':'a','usage':{'cache_read_input_tokens':350000}}})
        self.append({'type':'assistant','entrypoint':'claude-vscode','message':{'id':'a','usage':{'output_tokens':60000}}})
        self.assertEqual(self.run_hook()['decision'],'block')
    def test_large_new_prompt_and_tool_output_have_conservative_reserve(self):
        self.assistant(390000)
        self.assertEqual(self.run_hook(prompt='x'*60000)['decision'],'block')
        self.run_hook('PostCompact');self.assistant(390000,'next')
        result=self.run_hook('PostToolBatch',tool_calls=[{'tool_response':'x'*60000}])
        self.assertIs(result['continue'],False)
        self.assertEqual(self.run_hook()['decision'],'block')  # cannot bypass by sending a tiny prompt
    def test_estimate_alone_never_latches_or_stops_a_batch(self):
        # seen once: real context 64k, a subagent's structured response estimated past 250k -> session locked
        self.assistant(64000)
        result=self.run_hook('PostToolBatch',tool_calls=[{'tool_response':'字'*70000}])
        self.assertNotIn('continue',result);self.assertIn('systemMessage',result)
        self.assertEqual(self.run_hook(),{})
        self.assertEqual(self.run_hook(prompt='字'*70000)['decision'],'block')  # one huge prompt still stopped
        self.assertEqual(self.run_hook(),{})  # but not latched
    def test_structured_tool_response_counts_content_only(self):
        self.assistant(64000)
        response={'content':[{'type':'text','text':'short report'}],'agent_transcript':'x'*400000}
        self.assertEqual(self.run_hook('PostToolBatch',tool_calls=[{'tool_response':response}]),{})
    def test_partial_json_line_is_retried_after_completion(self):
        row={'type':'assistant','entrypoint':'claude-vscode','message':{'id':'a','usage':{'input_tokens':420000}}}
        encoded=json.dumps(row)
        with self.transcript.open('a') as output:output.write(encoded[:40])
        self.assertEqual(self.run_hook(),{})
        with self.transcript.open('a') as output:output.write(encoded[40:]+'\n')
        self.assertEqual(self.run_hook()['decision'],'block')
    def test_replaced_transcript_does_not_keep_stale_large_context(self):
        self.assistant(250000);self.run_hook()
        self.transcript.write_text('')
        self.assistant(1000,'new')
        self.assertEqual(self.run_hook(),{})
    def test_openai_style_cache_is_not_counted_twice(self):
        self.assertEqual(guard.usage_size({'prompt_tokens':100000,'prompt_cache_hit_tokens':80000,'completion_tokens':1000}),101000)
    def test_state_contains_only_counters_no_private_text(self):
        self.assistant(310000);self.run_hook(prompt='secret-test-content')
        text=next((self.home/'context-guard-state').glob('*.json')).read_text()
        self.assertNotIn('secret-test-content',text);self.assertNotIn('transcript_path',text)
    def test_unrelated_file_cannot_be_read(self):
        elsewhere=self.home/'other.jsonl';elsewhere.write_text('secret')
        self.assertEqual(self.run_hook(transcript_path=str(elsewhere)),{})


if __name__=='__main__':unittest.main()
