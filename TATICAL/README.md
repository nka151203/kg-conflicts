# TACTICAL: A framework for building Wikipedia-derived Timelines of Atomic Changes
This is the official repository for the paper 'TACTICAL: A framework for building Wikipedia-derived Timelines of Atomic Changes'. 


[![Hugging Face](https://img.shields.io/badge/HuggingFace-Model-yellow?logo=huggingface)](https://huggingface.co/tacticalv2)
[![Paper](https://img.shields.io/badge/Paper-arXiv-blue?logo=arxiv)](https://arxiv.org/)
[![Email](https://img.shields.io/badge/Contact-Email-green?logo=gmail)](mailto:borkakotyh@cardiff.ac.uk)
## Introduction

Large Language Models (LLMs) are typically trained on raw web text without explicit temporal grounding, leading to temporal misalignment—LLMs often struggle to recall or reason about when events occurred, especially for recent events due to limited data or pretraining cutoffs. Existing solutions include fine-tuning on up-to-date data, retrieval-augmented generation, and knowledge editing, but building datasets that accurately reflect changes to events or entities remains a challenge. Free text datasets are particularly valuable, as they provide richer context and capture nuanced relationships.

Wikipedia, with its comprehensive and less biased revision histories, offers an ideal resource for constructing such datasets. TACTICAL introduces a methodology for creating timelines of Wikipedia entities and events by extracting revision pairs from article histories and categorizing them based on the atomicity of changes. Our findings show that LLMs have difficulty recalling event and entity timelines, even if encountered during pretraining. However, TACTICAL provides an effective approach for building temporally grounded datasets, helping to improve LLMs' temporal reasoning and knowledge updating capabilities.



## Training the LMs

Use the following function call to train the model.

```
python3 scr/lm_trainer.py   -train      path_to_training_dataset
                            -test       path_to_test_dataset 
                            -model      path_to_save_the_model [Required]
                            -eval       path_to_save_all_evaluation_results [Required]
                            -log        path_to_save_logs [Required]
                            -dataset    path_to_huggingface_dataset [Required]
```

## Prompting LLMs for Information Change

Use the following function to collect the prompting responses from LLMs used in the experiments.

```
python3 scr/prompting_change_nochange.py    -data   path_to_data_files_or_hf_dataset
                                            -output path_to_save_output

```



## Citation

If you use this code or model in your research, please cite our paper:

```
@article{borkakoty2025tactical,
  title={TACTICAL: A framework for building Wikipedia-derived Timelines of Atomic Changes},
  author={Hsuv Borkakoty, Luis Espinosa-Anke},
  journal={Proceedings of the 28th European Conference on Artificial Intelligence (ECAI 2025)},
  year={2025}
}
