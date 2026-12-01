import gc
import pandas as pd
import torch
from transformers import AutoTokenizer, AutoModelForCausalLM, BitsAndBytesConfig
from daatasets import load_dataset
import argparse
from argparse import ArgumentParser
import json
import os

system_message = """ You are an expert NLP system and classifier and you excel in detection of information change given a pair of text from Wikipedia Article revisions and find if there is any change or no_change in the versions of text in terms of their contents. 

Your task is to detect if there is any information change in the version 2 of the text with respect to version 1, and label it as 'change', or 'no_change'.

The meaning of the labels are as follows:
    - 'change': There are information changes in version 2 with respect to version 1 that are significant and substantial.
    - 'no_change': There is no information change in version 2 with respect to version 1, or the information change is minimal and insignificant (like syntactic change or added information that complements already existing point).

The 'information change' mentioned here can be attributed to some event that might have happened during the timespan between timestamp 1 and timestamp 2, but not before timestamp 1, and changes the necessary cpntents (including definitions, properties or anything that can define understanding of the reader to the entity) of the entity in version 2 with respect to version 1.

You will given the following data:
{
    title: str, # title of the Wikipedia article
    timestamp1: str, # timestamp of version 1 of the Wikipedia article
    version1: str, # text of version 1 of the Wikipedia article
    timestamp2: str, # timestamp of version 2 of the Wikipedia article
    version2: str, # text of version 2 of the Wikipedia article
}

Your output must be returned as label where the label is change or no_change. The label is the only acceptable output. Your output can only be the label and must not contain any other text or explanation.
"""

example_message = """ Here are some examples to help you understand the task better:"""
example_1_user = """
{
    title: Marco Sørensen,
    timestamp1:  2020-01-13T05:12:09Z,
    version1: Marco L. Sørensen (born 6 September 1990) is a Danish racing driver currently racing for Aston Martin Racing as a factory driver in the FIA World Endurance Championship. He was part of the Renault Driver Development. He has competed in such series as Eurocup Formula Renault 2.0, ADAC Formel Masters and the British Formula Ford Championship. His younger brother, Lasse, is also a racing driver and currently competes in the NASCAR Whelen Euro Series. Sørensen made his debut in karting back in 1994 and had his first real race in 1998. He began Formula racing in 2006 with Formula Ford Denmark. In 2008 was he able to place fourth in the ADAC Formel Masters despite only completing half of the season. Sørensen was taken under Renault's wing and became a part of the 2009 Renault Driver Development Programme with Davide Valsecchi and Charles Pic. That made him able to move up to Formula Renault in 2009 with Formula Renault 2.0 Northern European Cup and the Eurocup. Later that year, the programme was shut down because of financial problems which set Sørensen's career back. In the middle of 2010 Sørensen was able to secure a drive in the German Formula Three series, with Brandl Motorsport. He continued in 2011 and finished runner-up in the series after a tough battle with eventual champion Richie Stanaway. Sørensen had no plans for 2012 until Lotus called him and offered a test in the Formula Renault 3.5, in which he impressed sufficiently to be offered a seat alongside former title rival Stanaway at the team. He took his first win in the Formula Renault 3.5 Series at the first race at Spa, having already retired from a commanding position due technical problems in the second race at Aragon. Another potential win slipped from Sørensen's grasp at the second race at Silverstone, suffering a puncture whilst leading comfortably on the final lap. After two more second-place finishes, he finished the season in joint fifth position with Nick Yelloly. Sørensen had another disaster season with engine problems in 2013 Formula Renault 3.5, but managed to take pole and victory in both races at Red Bull Ring. In 2014, Sørensen switched to GP2, replacing Tio Ellinas at MP Motorsport for the races at Silverstone and beyond. That same year, he took his first GP2 win in Sochi. He switched to Carlin, replacing the Sauber-bound Felipe Nasr, for the 2015 season, his first full season in GP2. In September 2013, Sørensen undertook a tyre test at Circuit Paul Ricard with the Lotus F1 team and has become one of Lotus's test drivers. In 2015 Sørensen joined the Dane Train with Nicki Thiim and Christoffer Nygaard and became a full-time factory driver for Aston Martin. He continued with Nicki Thiim after 2015 where Aston Martin Racing cut one of their GTE Pro cars out of the series. With Nicki he took his first endurance win in Austin in 2016 where they later manage to take the GT Championship. The #95 is mostly just driven by Sørensen and Nicki Thiim in which it still goes under the name the Dane Train. † As Sørensen was a guest driver, he was ineligible to score points. * Season still in progress. (key) (Races in bold indicate pole position; races in italics indicate fastest lap) † As Sørensen was a guest driver, he was ineligible to score points. (key) (Races in bold indicate pole position) (Races in italics indicate fastest lap) (key) (Races in bold indicate pole position) (Races in italics indicate fastest lap) * Season still in progress. (key) (Races in bold indicate pole position) (Races in italics indicate fastest lap),
    timestamp2: 2021-12-06T17:13:24Z,
    version2: Marco L. Sørensen (born 6 September 1990) is a Danish racing driver currently racing for Aston Martin Racing as a factory driver in the FIA World Endurance Championship. He was part of the Renault Driver Development. He has competed in such series as Eurocup Formula Renault 2.0, ADAC Formel Masters and the British Formula Ford Championship. His younger brother, Lasse, is also a racing driver and currently competes in the NASCAR Whelen Euro Series. Sørensen made his debut in karting back in 1994 and had his first real race in 1998. He began Formula racing in 2006 with Formula Ford Denmark. In 2008 was he able to place fourth in the ADAC Formel Masters despite only completing half of the season. Sørensen was taken under Renault's wing and became a part of the 2009 Renault Driver Development Programme with Davide Valsecchi and Charles Pic. That made him able to move up to Formula Renault in 2009 with Formula Renault 2.0 Northern European Cup and the Eurocup. Later that year, the programme was shut down because of financial problems which set Sørensen's career back. In the middle of 2010 Sørensen was able to secure a drive in the German Formula Three series, with Brandl Motorsport. He continued in 2011 and finished runner-up in the series after a tough battle with eventual champion Richie Stanaway. He also had one-off entry at Silverstone in 2011 Formula 3 Euro Series with Mücke Motorsport, winning the reverse-grid race. Sørensen had no plans for 2012 until Lotus called him and offered a test in the Formula Renault 3.5, in which he impressed sufficiently to be offered a seat alongside former title rival Stanaway at the team. He took his first win in the Formula Renault 3.5 Series at the first race at Spa, having already retired from a commanding position due technical problems in the second race at Aragon. Another potential win slipped from Sørensen's grasp at the second race at Silverstone, suffering a puncture whilst leading comfortably on the final lap. After two more second-place finishes, he finished the season in joint fifth position with Nick Yelloly. Sørensen had another disaster season with engine problems in 2013 Formula Renault 3.5, but managed to take pole and victory in both races at Red Bull Ring. In 2014, Sørensen switched to GP2, replacing Tio Ellinas at MP Motorsport for the races at Silverstone and beyond. That same year, he took his first GP2 win in Sochi. He switched to Carlin, replacing the Sauber-bound Felipe Nasr, for the 2015 season, his first full season in GP2. In September 2013, Sørensen undertook a tyre test at Circuit Paul Ricard with the Lotus F1 team and has become one of Lotus's test drivers. In 2015 Sørensen joined the Dane Train with Nicki Thiim and Christoffer Nygaard and became a full-time factory driver for Aston Martin. He continued with Nicki Thiim after 2015 where Aston Martin Racing cut one of their GTE Pro cars out of the series. With Nicki he took his first endurance win in Austin in 2016 where they later manage to take the GT Championship. The #95 is mostly just driven by Sørensen and Nicki Thiim in which it still goes under the name the Dane Train. † As Sørensen was a guest driver, he was ineligible to score points. (key) (Races in bold indicate pole position) (Races in italics indicate fastest lap) (key) (Races in bold indicate pole position) (Races in italics indicate fastest lap) ‡13th in LMP2. Fourth in LMP2 Pro-Am. (key) (Races in bold indicate pole position) (Races in italics indicate fastest lap) † As Sørensen was a guest driver, he was ineligible to score points.
}

"""
example_1_system = """no_change"""

example_2_user="""
{
  title: COVID-19_pandemic,
  timestamp1: 2020-01-05T15:58:49Z,
  version1:  2019-2020 China pneumonia outbreak, or China pnumonia, commonly known as Wuhan pnumia (Chinese: ; pinyin: whn fiyn) or pneumonia of unknown origin (Chinese: ; pinyin: bmng yunyn fiyn), is the pneumonia outbreak firstly discovered in Huanan Seafood Market in Wuhan, China.
  timestamp2: 2020-05-11T08:16:41Z,
  version2: The COVID-19 pandemic, also known as the coronavirus pandemic, is an ongoing pandemic of coronavirus disease 2019 (COVID19) caused by severe acute respiratory syndrome coronavirus 2 (SARSCoV2). The outbreak was first identified in Wuhan, China, in early December 2019. The World Health Organization declared the outbreak a Public Health Emergency of International Concern on 30 January, and a pandemic on 11 March. As of 10 March 2023, more than 676million cases of COVID-19 have been reported in over countries and territories, resulting in more than 6. 88million deaths. More than people have recovered. Common symptoms include fever, cough, fatigue, shortness of breath, and loss of smell. Complications may include pneumonia and acute respiratory distress syndrome. The time from exposure to onset of symptoms is typically around five days, but may range from two to fourteen days. There is no known vaccine or specific antiviral treatment.
}
"""

example_2_system = """change"""

example_3_user = """
{
title: Björn Kopplin,
timestamp1: 2015-05-28T03:15:10Z,
version1: Björn Kopplin (born 7 January 1989) is a German footballer who plays as a right back for Union Berlin. Kopplin was named in Bayern Munich's squad for the 2008–09 and 2009–10 UEFA Champions League. He was given the number 37 in the first team. On 13 June 2010, VfL Bochum announced that they had signed Kopplin for the following season. Kopplin was part of the Germany squad that won the 2008 UEFA Under-19 Championship. Kopplin is member of the Germany U-20 team and played with the team at 2009 FIFA U-20 World Cup and scored two goals in the Round of 16. As of 17 July 2013,
timestamp2: 2016-04-12T04:21:53Z,
version2: Björn Kopplin (born 7 January 1989) is a German footballer who plays as a right back for Preußen Münster. Kopplin was named in Bayern Munich's squad for the 2008–09 and 2009–10 UEFA Champions League. He was given the number 37 in the first team. On 13 June 2010, VfL Bochum announced that they had signed Kopplin for the following season. Kopplin was part of the Germany squad that won the 2008 UEFA Under-19 Championship. Kopplin is member of the Germany U-20 team and played with the team at 2009 FIFA U-20 World Cup and scored two goals in the Round of 16. As of 17 July 2013
}
"""
example_3_system = """change"""


user_message = """ Now its your turn:
You will be given two versions of text for the input below. Carefully compare version1 and version2 in order to detect different types of information changes in version 2 with respect to version 1. You must always label it as 'change', or 'no_change' returned as the label text only.

Input:

INPUT_DICT_TOREPLACE

Output:

"""

chat_zero_shot = [
  {"role": "system", 
   "content": system_message},
  {"role": "user", 
   "content": user_message+"\n\nOUTPUT:\n"},
]

chat_few_shot = [
    {"role": "system", 
    "content": system_message+example_message},
    {
    "role": "user",
    "content": example_1_user
    },
    {"role": "system",
    "content": example_1_system
    },
    {
    "role": "user",
    "content": example_2_user
    },
    {"role": "system",
    "content": example_2_system
    },
    {"role": "user",
    "content": example_3_user
    },
    {"role": "system",
    "content": example_3_system
    },
    {"role": "user", 
    "content": user_message},
]


chat_zero_shot_mistral = [
  {
    "role": "user", 
    "content": system_message
  },
   {
    "role": "assistant", 
    "content": "Thank you for your instructions. I will use the information provided to identify the label as: change/no-change."
  },
  {
    "role": "user", 
    "content": user_message
  },
  {
    "role": "assistant", 
    "content": ""
  }
]

chat_few_shot_mistral = [
    {
        "role": "user", 
        "content": system_message+'\n'
    },
    {
    "role": "assistant", 
    "content": "Thank you for your instructions. I will use the information provided and follow the Instructions to return the output.\n"
    },
    {
    "role": "user", 
    "content": example_message+ example_1_user
    },
    {"role": "assistant",
    "content": example_1_system
    },
    {
    "role": "user",
    "content": example_2_user
    },
    {"role": "assistant",
    "content": example_2_system
    },
    {"role": "user",
    "content": example_3_system},
    {"role": "assistant",
    "content": example_3_user},
    {
    "role": "user", 
    "content": user_message+'\n'
    }
]


def create_prompt(model_name, prompt_type):
    if 'llama' in model_name.lower() or 'opt' in model_name.lower() or 't5' in model_name.lower() or 'qwen' in model_name.lower() or 'phi' in model_name.lower() :
        tokenizer = AutoTokenizer.from_pretrained(model_name)
        if prompt_type == 'few_shot':
            return tokenizer.apply_chat_template(chat_few_shot, tokenize=False, add_generation_prompt=True)
        else:
            return tokenizer.apply_chat_template(chat_zero_shot, tokenize=False, add_generation_prompt=True)
        
    elif 'mistral' in model_name.lower() or 'gemma' in model_name.lower():
        tokenizer = AutoTokenizer.from_pretrained(model_name)
        if prompt_type == 'few_shot':
            return tokenizer.apply_chat_template(chat_few_shot_mistral, tokenize=False, add_generation_prompt=True)
        else:
            return tokenizer.apply_chat_template(chat_zero_shot_mistral, tokenize=False, add_generation_prompt=True)
    else:
        return "Invalid model name"


def read_json_file(file_path):
    if os.path.exists(file_path) and os.path.getsize(file_path) > 0:
        with open(file_path, 'r') as file:
            print(f"Reading JSON file from {file_path}")
            return json.load(file)
    else:
        print(f"File {file_path} does not exist or is empty.")
        return []  

def write_json_file(file_path, data):
    with open(file_path, 'w') as file:
        json.dump(data, file)
        print(f"Written data to JSON file at {file_path}")

def extract_llama_responses(df, model_name, prompt, prompt_approach, exp_name, pred_path):
    reasons = []
    model_name = model_name.split('/')[1]
    df[model_name+'_response'] = ''
    intr_dir = os.path.join(pred_path, 'temporal_sensitivity'+'_'+prompt_approach+'_'+model_name+'_intermediate')
    if not os.path.exists(intr_dir):
        os.makedirs(intr_dir)
        print(f"Created directory at {intr_dir}")
    
    file_path = f'{intr_dir}/{prompt_approach}_{exp_name}.txt'
    max_context_length = model.config.max_position_embeddings
    count = 0

    with open(file_path, 'a') as file:
        for i in df.index:
            try:
                print(f"Processing row: {i} out of {len(df)}")
                print(f"Processing row: {i} out of {len(df)}")

                if df.at[i, model_name+'_response'] == '':
                    input_ids = tokenizer.encode(
                        prompt.replace('INPUT_DICT_TOREPLACE', df.at[i, 'prompt']),
                        return_tensors='pt'
                    ).to(model.device)

                    if input_ids.shape[1] >= max_context_length:
                        print(f"Input exceeds context length of {max_context_length} tokens. Truncating.")
                        input_ids = input_ids[:, -3800:]

                    prompt_length = input_ids.shape[1]
                    print(f"Prompt length: {prompt_length}")
                    print(f"Prompt length: {prompt_length}")

                    max_allowed_length = max_context_length - input_ids.shape[1]
                    token_count = 8000
                    max_length = input_ids.shape[1] + min(token_count, max_allowed_length)

                    output = model.generate(
                        input_ids, 
                        max_length=max_length, 
                        eos_token_id=model.config.eos_token_id,
                        num_return_sequences=1,
                        no_repeat_ngram_size=3
                    )

                    response_text = tokenizer.decode(output[0][prompt_length:], skip_special_tokens=True)
                    label = response_text.split()[0].lower()

                    if label not in ['change', 'no_change']:
                        print(f"Warning: Unexpected label '{label}' at row {i}. Full response: {response_text}")

                    file.write(label + '\n')
                    reasons.append(label)
                    df.at[i, model_name+'_response'] = label
                    df.at[i, model_name+'_full_response'] = response_text

                    torch.cuda.empty_cache()
                    gc.collect()
                else:
                    print(f"No issue with row: {i}")

                if count % 300 == 0:
                    print(f"Saving intermediate results after processing {count} rows.")
                    df.to_csv(f"{intr_dir}/intermediate_{count}_rows.csv", index=False)

            except torch.cuda.OutOfMemoryError:
                print(f"OOM error encountered at row {i}. Skipping this row.")
                torch.cuda.empty_cache()
                gc.collect()

    print(f"Completed: {count} out of {len(df['prompt'])} and written to file")   
    return df, reasons


if __name__ == "__main__":

    parser = argparse.ArgumentParser(description='Prompt LLMs to collect change/nochange labels')
    parser.add_argument('-data', '--data_path', help='Input file: path to probing data')
    parser.add_argument('-output', '--output_path', help='Path to output file')


    #-------------Data and output paths-------------
    data_path = parser.parse_args().data_path
    predictions_dir = parser.parse_args().output_path
    #-------------------------------------------------------------
    # Prepare dataframe
    if data_path is not None and os.path.exists(data_path):
        df = pd.read_csv(data_path, lineterminator='\n')
    else:
        print("Loading tacticalv2/tactical_change_nochange_dataset from HuggingFace...")
        dataset = load_dataset("tacticalv2/tactical_change_nochange_dataset")
        # Merge train, test, val splits
        df = pd.concat([
            pd.DataFrame(dataset["train"]),
            pd.DataFrame(dataset["test"]),
            pd.DataFrame(dataset["validation"])
        ], ignore_index=True)

    #df = pd.read_csv(data_path,lineterminator='\n') #pd.concat([df_atomic_change, df_multiple_change])
    df = df.sample(frac=1).reset_index(drop=True)   
    df = df.dropna()

    #df['prompt'] = df.apply(lambda x: f"""{{'title': '{x['title']}', \
                                                # 'timestamp1': '{x['revision_timestamp_1']}',\
                                                # 'version1': '{x['text1']}', \
                                                # 'timestamp2': '{x['revision_timestamp_2']}',\ 
                                                # 'version2': '{x['text2']}'}}""", axis=1)

    df = df.rename(columns={'text': 'prompt'}) if 'text' in df.columns else df

    models = [
            #
            'meta-llama/Llama-3.2-3B-Instruct',
            'google/gemma-2-2b-it',
            'meta-llama/Llama-3.1-8B-Instruct',
            'Qwen/Qwen2.5-7B-Instruct',
        ]

    bnb_config = BitsAndBytesConfig(
    load_in_4bit=True,
    bnb_4bit_quant_type="nf4",
    bnb_4bit_compute_dtype=torch.float16,
    bnb_4bit_use_double_quant=True,
    )

    prompt_approaches = ['zero-shot', 'few-shot']
    exp_name = 'SLLM_temporal_change_sensitivity'
    for model_id in models:
        print(f"===============Loading model: {model_id}====================")
        tokenizer = AutoTokenizer.from_pretrained(model_id, use_fast=True)
        tokenizer.pad_token_id = tokenizer.eos_token_id
        model = AutoModelForCausalLM.from_pretrained(
            model_id,
            low_cpu_mem_usage=True,
            quantization_config=bnb_config,
            device_map={"": 0}
        )

        tokenizer.pad_token_id = tokenizer.eos_token_id

        print(f"Model {model_id} loaded on device {model.device}")
        model_name = model_id.split('/')[1]

        for prompt_approach in prompt_approaches:
            if prompt_approach == 'zero-shot':
                prompt = create_prompt(model_id, prompt_approach)
            else:
                prompt = create_prompt(model_id, prompt_approach)

            #print(f"Prompt: {prompt}")
            print(f"Prompt Approach: {prompt_approach}")

            final_dir = os.path.join(predictions_dir, f"{prompt_approach}_{model_name}")
            if not os.path.exists(final_dir):
                os.makedirs(final_dir)

            df, reasons = extract_llama_responses(df, model_id, prompt, prompt_approach, exp_name, predictions_dir)
            output_path = f"{final_dir}/change_nochange_{prompt_approach}_{exp_name}_FULL_FINAL_OUTPUT.csv"
            df.to_csv(output_path, index=False)

            gc.collect()
            torch.cuda.empty_cache()

            print(f"Completed: {prompt_approach}_{exp_name}")
            print('=' * 200)
        del model, tokenizer
        gc.collect()
        torch.cuda.empty_cache()
        print(f"Completed: {model_id}")

        print(f"==========================Completed: {model_id}==========================")
