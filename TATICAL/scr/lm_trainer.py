
import torch
import transformers
from transformers import AutoTokenizer,AutoModelForSequenceClassification, AutoModelForMaskedLM,DefaultDataCollator,Trainer,TrainingArguments,DataCollatorWithPadding,DataCollatorForTokenClassification
from datasets import load_dataset, load_from_disk,load_metric,Dataset,concatenate_datasets
import numpy as np
import pandas as pd
import torch
import torch.nn.functional as F
from sklearn.metrics import accuracy_score
import json
import argparse
from os.path import join as pjoin
import os
os.environ["WANDB_DISABLED"] = "true"
from sklearn.metrics import classification_report, confusion_matrix
import seaborn as sns
import matplotlib.pyplot as plt

from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score

def compute_metric_all(eval_pred):
    logits, labels = eval_pred
    predictions = np.argmax(logits, axis=-1)

    num_classes = logits.shape[-1]
    metrics = {}

    for class_idx in range(num_classes):
        binary_labels = (labels == class_idx).astype(int)
        binary_predictions = (predictions == class_idx).astype(int)

        accuracy = accuracy_score(binary_labels, binary_predictions)
        precision = precision_score(binary_labels, binary_predictions)
        recall = recall_score(binary_labels, binary_predictions)
        f1 = f1_score(binary_labels, binary_predictions)

        metrics.update({
            f'accuracy_class_{class_idx}': accuracy,
            f'precision_class_{class_idx}': precision,
            f'recall_class_{class_idx}': recall,
            f'f1_class_{class_idx}': f1
        })
    print(metrics)
    return metrics



def preprocess_data(data_to_process,tokenizer,max_input=512):
    inputs = [dialogue for dialogue in data_to_process['text']]
    model_inputs = tokenizer(inputs,  max_length=max_input,padding='longest',truncation=True)
    label_index = [0,1]
    labels = [label_index.index(label_val) for label_val in data_to_process['label']]
    model_inputs['labels'] = torch.tensor(labels)  # convert to tensor
    #print(model_inputs['labels'])
    return model_inputs


def train_model(model, training_args, tokenized_data, data_collator, compute_metric_all, model_name, output_log_training):
    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=tokenized_data['train'],
        data_collator=data_collator,
        compute_metrics=compute_metric_all
    )
    trainer.train()

    # Save the training logs
    df = pd.DataFrame(trainer.state.log_history)
    df.to_csv(f'{output_log_training}/{model_name}_train_log.csv', index=False)

    trained_model = trainer.model

    return trainer, trained_model



def evaluate_model(model, tokenizer, model_name, test_file_path, output_path, batch_size=8,max_length=512):
    test_data = load_dataset("csv", data_files={"test": test_file_path})['test']
    test_dataloader = torch.utils.data.DataLoader(test_data, batch_size=batch_size)
    model.eval()
    predicted_labels = []
    true_labels = []

    with torch.no_grad():
      for batch in test_dataloader:

        inputs = tokenizer(batch['text'], padding=True, truncation=True, return_tensors='pt', max_length=max_length)
        inputs = {k: v.to(model.device) for k, v in inputs.items()}
        logits = model(**inputs).logits
        predicted_batch_labels = torch.argmax(logits, dim=-1)
        predicted_labels.extend(predicted_batch_labels.tolist())
        true_labels.extend(batch['label'].tolist())

    predicted_labels_tensor = torch.tensor(predicted_labels)
    true_labels_tensor = torch.tensor(true_labels)
    true_zeros = ((predicted_labels_tensor == 0) & (true_labels_tensor == 0)).sum().item()
    true_ones = ((predicted_labels_tensor == 1) & (true_labels_tensor == 1)).sum().item()
    print('True zeros: {}'.format(true_zeros))
    print('True ones: {}'.format(true_ones))

    accuracy = accuracy_score(true_labels, predicted_labels)
    precision = precision_score(true_labels, predicted_labels)
    recall = recall_score(true_labels, predicted_labels)
    f1 = f1_score(true_labels, predicted_labels)
    print(f"Accuracy: {accuracy}, Precision: {precision}, Recall: {recall}, F1 Score: {f1}")

    df = pd.read_csv(test_file_path)
    df['pred'] = predicted_labels
    model_name = model_name.split('/')[-1]
    df.to_csv(f'{output_path}/{model_name}_test_pred.csv', index=False)

    return df, predicted_labels, accuracy, precision, recall, f1





def generate_metrics_and_save_plot(df, model_name, output_directory):
    true_labels_list = df.label.tolist()
    predicted_labels_list = df.pred.tolist()

    #Count the number of true zeros and true ones
    true_zeros = ((np.array(predicted_labels_list) == 0) & (np.array(true_labels_list) == 0)).sum()
    true_ones = ((np.array(predicted_labels_list) == 1) & (np.array(true_labels_list) == 1)).sum()
    print('True zeros: {}'.format(true_zeros))
    print('True ones: {}'.format(true_ones))

    #Print and save classification report
    report = classification_report(true_labels_list, predicted_labels_list, target_names=['0', '1'])
    print(report)
    with open(f'{output_directory}/{model_name}_classification_report.txt', 'w') as f:
        f.write(report)

    #Generate and save confusion matrix plot
    cm = confusion_matrix(true_labels_list, predicted_labels_list)
    plt.figure(figsize=(8, 6))
    ax = sns.heatmap(cm, annot=True, fmt='g', cmap='Blues')
    ax.set_xlabel('Predicted labels')
    ax.set_ylabel('True labels')
    ax.set_title(f'Confusion Matrix for {model_name}')
    ax.xaxis.set_ticklabels(['0', '1'])
    ax.yaxis.set_ticklabels(['0', '1'])
    plt.savefig(f'{output_directory}/{model_name}_confusion_matrix.png')
    plt.close()

def create_output_directory(output_directory):
    if not os.path.exists(output_directory):
        os.mkdir(output_directory)
    
def main(train_path,test_path,model_path,output_log_eval,output_log_training,output_path_model,dataset_name):
    eval_metrics = pd.DataFrame(columns=['Model', 'Accuracy', 'Precision', 'Recall', 'F1_Score'])

    models = {
        'bert-base-uncased': 512,
        'bert-large-uncased': 512,
        'distilbert-base-uncased': 512,
        'albert-base-v2': 512,
        'albert-large-v2': 512,
        'roberta-base': 512,
        'roberta-large': 512
    }

    for model_name in models.keys():
        max_input = models[model_name]
        max_target = 1
        batch_size = 8
        print('Initiating Process')

        output_path_model = output_path_model+'/'+model_name.split('/')[-1]
        create_output_directory(output_path_model)
        output_log_training = output_log_training+'/'+model_name.split('/')[-1]
        create_output_directory(output_log_training)

        model_checkpoints = model_name
        path_to_model = pjoin(model_path,model_name.split('/')[-1],model_name)
        tokenizer = AutoTokenizer.from_pretrained(model_name)
        model = AutoModelForSequenceClassification.from_pretrained(model_name, num_labels=2)
        device = torch.device("cuda") if torch.cuda.is_available() else torch.device("cpu")
        model = model.to(device)
        dataset = load_dataset("csv", data_files={"train": train_path, "test" : test_path})

        try:
            if train_path and test_path:  #Local CSV files
                dataset = load_dataset("csv", data_files={"train": train_path, "test": test_path})
            else:  #Hugging Face dataset name
                dataset = load_dataset(dataset_name)
        except Exception as e:
            raise ValueError(f"Failed to load dataset: {e}")
        #tokenized_data = dataset.map(preprocess_data, batched = True,remove_columns= ['label','text']) #,'Unnamed: 0'

        tokenized_data = dataset.map(lambda batch: preprocess_data(batch, tokenizer,max_input), batched=True, remove_columns=['label', 'text'])

        print(len(tokenized_data['train']))
        print(len(tokenized_data['test']))
        data_collator = DataCollatorWithPadding(tokenizer)
        print('Data and model Loaded')
        #Define the training arguments
        training_args = TrainingArguments(
            output_dir= output_path_model,
            evaluation_strategy = "no",
            #save_strategy="epoch",
            learning_rate= 2e-6,
            per_device_train_batch_size= 8,
            per_device_eval_batch_size= 8,
            num_train_epochs= 20, #20,
            #weight_decay=0.001,
            push_to_hub=False,
            logging_dir= output_log_training,
            logging_steps= 100,
            save_total_limit=2,
            #load_best_model_at_end=True,
            metric_for_best_model="f1",
            gradient_accumulation_steps = 4,
            do_eval=False,
            do_train=True,
            #set wandb to false
            report_to=None,
            warmup_steps=100,
            )
        
        trainer, trained_model = train_model(model, training_args, tokenized_data, data_collator, compute_metric_all, model_name, output_log_training)

        token = 'YOUR_HUGGINGFACE_TOKEN'
        mname = model_name.split('/')[-1]
        repo_id = 'REPO_NAME/'+mname+'_temporal_classifier'
        trainer.model.push_to_hub(repo_id, use_auth_token=token)
        tokenizer.push_to_hub(repo_id,use_auth_token=token)

        # Evaluate the model
        #df,predicted_labels = evaluate_model(trained_model, tokenizer, model_name, test_path, output_log_eval, batch_size=batch_size)

        df, predicted_labels, accuracy, precision, recall, f1 = evaluate_model(
                trained_model, tokenizer, model_name, test_path, output_log_eval, batch_size=batch_size
            )
        eval_metrics = eval_metrics.append({
            'Model': model_name,
            'Accuracy': accuracy,
            'Precision': precision,
            'Recall': recall,
            'F1_Score': f1
        }, ignore_index=True)

        del model, trained_model, tokenizer, tokenized_data, data_collator, training_args, trainer

        #Generate metrics and save confusion matrix plot
        generate_metrics_and_save_plot(df, model_name, output_log_eval)

    eval_metrics.to_csv(f'{output_log_eval}/eval_metrics.csv', index=False)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='Train Models for Temporal Classification')
    parser.add_argument('-train', '--train_file', help='Input file: path to Train data')
    parser.add_argument('-test', '--test_file', help='Path to test file')
    parser.add_argument('-model', '--model_path', help='Path to save model', required=True)
    parser.add_argument('-eval', '--eval_path', help='path to save eval results', required=True)
    parser.add_argument('-log', '--log_path', help='path to log file', required=True)
    parser.add_argument('-dataset', '--dataset_name', help='Hugging Face dataset name', default='tacticalv2/tactical_change_nochange_dataset', required=True)

    args = parser.parse_args()
    train_path = args.train_file
    test_path = args.test_file
    model_path = args.model_path
    output_log_eval = args.eval_path
    output_log_training = args.log_path
    output_path_model = args.model_path
    dataset_name = args.dataset_name

    main(train_path,test_path,model_path,output_log_eval,output_log_training,output_path_model, dataset_name)

