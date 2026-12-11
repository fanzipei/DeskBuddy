"""Model source metadata shared by settings and the local API adapters."""
PROVIDERS = ('ollama', 'unsloth', 'strata')
LABELS = {'ollama': 'Ollama', 'unsloth': 'Unsloth Studio', 'strata': 'Strata'}
URL_FIELDS = {'ollama': 'ollama_url', 'unsloth': 'unsloth_url', 'strata': 'strata_url'}
MODEL_FIELDS = {'ollama': 'model', 'unsloth': 'unsloth_model', 'strata': 'strata_model'}
OPENAI_PROVIDERS = ('unsloth', 'strata', 'myllm')
LABELS['myllm'] = 'MyLLM'
MODEL_FIELDS['myllm'] = 'myllm_model'
