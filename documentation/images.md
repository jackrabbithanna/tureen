# Image generation

The **Images** section generates images from a prompt.

Image models are offered by OpenAI, OpenRouter, the Vercel AI Gateway, and Google Gemini (see [what each host type supports](hosts-and-providers.md#what-each-host-type-supports)). They are listed in this section only. Other host types appear in the host selector with the reason they cannot be used.

## Generating

Choose **New Image** (Ctrl+Shift+G). Enter a prompt, attach reference images if the model takes them, and choose any of the settings the model offers:

- aspect ratio and resolution
- quality
- output format and background
- number of images
- seed

A setting left at **Model default** is not sent. The output format is PNG unless you choose another. Anything the model cannot take holds **Generate** back and explains why. References other than PNG and JPEG are converted to PNG before they are sent.

## Results

Each run shows its prompt, references, settings, any text the model wrote, and the cost where the server reports it. Every image can be:

- saved exactly as it came
- copied
- used as a reference for the next run

**Stop** cancels a run.

## On a Google Gemini host

- **The models** are Google's image models, told by their names, such as `gemini-3.1-flash-image` and `gemini-3-pro-image`.
- **The settings by model.** Every model takes 14 aspect ratios, from `1:8` to `8:1`, PNG or JPEG output, and up to 14 reference images. The resolution is offered by model, as Tureen has it for each: `1K` alone on `gemini-3.1-flash-lite-image`, `512` to `4K` on `gemini-3.1-flash-image`, none on `gemini-2.5-flash-image`, which makes one size; a model Tureen does not know offers `1K`. Only `gemini-nano-banana-3` offers a background. There is no number of images, quality or seed: a run makes one image.
- **Every image carries Google's SynthID watermark,** by Google's own documentation: see [What Google keeps and sees](hosts-and-providers.md#what-google-keeps-and-sees).
- A reply with no image fails: **The model answered without an image.** The model's text is kept with the run.
- The host reports no cost, so none is shown. The largest sizes can take minutes; a run waits up to ten.

## History

Sessions appear in the **Images** section under **Recent images**, with drafts, search, pinning, rename, deletion, and Markdown/JSON export. Reopening a session sends nothing.
